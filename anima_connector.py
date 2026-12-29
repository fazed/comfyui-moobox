# Adapted from comfyui-anima-3-8B by GumGum10 (MIT).
# The licence text is in LICENSES/anima-connector.txt.
import math

import torch
import torch.nn.functional as F
from torch import nn

import comfy.model_management
import comfy.ops
from comfy.ldm.anima.model import Attention


def sinusoidal_timestep_embedding(timesteps, dim):
    half = dim // 2
    frequencies = torch.exp(-math.log(10000) * torch.arange(half, device=timesteps.device, dtype=torch.float32) / half)
    # Anima's flow timestep runs from 0 to 1.
    angles = timesteps.float().reshape(-1, 1) * 1000.0 * frequencies
    return torch.cat((angles.cos(), angles.sin()), dim=-1)


class MultiHeadAttention(nn.Module):
    def __init__(self, query_dim, context_dim, num_heads, device=None, dtype=None, operations=None):
        super().__init__()
        self.num_heads = num_heads
        self.q_proj = operations.Linear(query_dim, query_dim, bias=False, device=device, dtype=dtype)
        self.k_proj = operations.Linear(context_dim, query_dim, bias=False, device=device, dtype=dtype)
        self.v_proj = operations.Linear(context_dim, query_dim, bias=False, device=device, dtype=dtype)
        self.o_proj = operations.Linear(query_dim, query_dim, bias=False, device=device, dtype=dtype)

    def forward(self, x, context, mask=None):
        q, k, v = [t.unflatten(-1, (self.num_heads, -1)).transpose(1, 2) for t in (self.q_proj(x), self.k_proj(context), self.v_proj(context))]
        return self.o_proj(F.scaled_dot_product_attention(q, k, v, attn_mask=mask).transpose(1, 2).flatten(2))


class TimestepModulatedNorm(nn.Module):
    def __init__(self, dim, device=None, dtype=None, operations=None):
        super().__init__()
        self.norm = operations.LayerNorm(dim, elementwise_affine=False, device=device, dtype=dtype)

    def forward(self, x, scale, shift):
        return self.norm(x) * (1.0 + scale.unsqueeze(1)) + shift.unsqueeze(1)


class SemanticResamplerBlock(nn.Module):
    def __init__(self, dim, source_dim, num_heads, mlp_hidden_dim, device=None, dtype=None, operations=None):
        super().__init__()
        self.cross_norm = TimestepModulatedNorm(dim, device=device, dtype=dtype, operations=operations)
        self.self_norm = TimestepModulatedNorm(dim, device=device, dtype=dtype, operations=operations)
        self.mlp_norm = TimestepModulatedNorm(dim, device=device, dtype=dtype, operations=operations)
        self.source_norm = operations.LayerNorm(source_dim, device=device, dtype=dtype)
        self.cross_attention = MultiHeadAttention(dim, source_dim, num_heads, device=device, dtype=dtype, operations=operations)
        self.self_attention = MultiHeadAttention(dim, dim, num_heads, device=device, dtype=dtype, operations=operations)
        self.mlp_in = operations.Linear(dim, 2 * mlp_hidden_dim, bias=False, device=device, dtype=dtype)
        self.mlp_out = operations.Linear(mlp_hidden_dim, dim, bias=False, device=device, dtype=dtype)
        # Scale and shift for the cross-attention, the self-attention and the MLP.
        self.time_modulation = operations.Linear(dim, 6 * dim, device=device, dtype=dtype)

    def forward(self, queries, source, time, mask):
        cross_scale, cross_shift, self_scale, self_shift, mlp_scale, mlp_shift = self.time_modulation(F.silu(time)).chunk(6, dim=-1)
        queries = queries + self.cross_attention(self.cross_norm(queries, cross_scale, cross_shift), self.source_norm(source), mask)
        normed = self.self_norm(queries, self_scale, self_shift)
        queries = queries + self.self_attention(normed, normed)
        gate, value = self.mlp_in(self.mlp_norm(queries, mlp_scale, mlp_shift)).chunk(2, dim=-1)
        return queries + self.mlp_out(F.silu(gate) * value)


class TimestepAwareSemanticResampler(nn.Module):
    """Compresses the tokens of all Qwen3.5 layers into a fixed number of semantic tokens, differently for each timestep."""

    def __init__(self, source_dim, output_dim, num_layers, num_queries, num_blocks, dim, num_heads, mlp_hidden_dim, device=None, dtype=None, operations=None):
        super().__init__()
        self.dim = dim
        self.query_tokens = nn.Parameter(torch.empty(1, num_queries, dim, device=device, dtype=dtype))
        self.layer_embeddings = nn.Parameter(torch.empty(num_layers, 1, source_dim, device=device, dtype=dtype))
        self.time_mlp = nn.Sequential(
            operations.Linear(dim, dim, device=device, dtype=dtype),
            nn.SiLU(),
            operations.Linear(dim, dim, device=device, dtype=dtype),
        )
        self.blocks = nn.ModuleList([
            SemanticResamplerBlock(dim, source_dim, num_heads, mlp_hidden_dim, device=device, dtype=dtype, operations=operations) for _ in range(num_blocks)
        ])
        self.output_norm = operations.LayerNorm(dim, device=device, dtype=dtype)
        self.output_projection = operations.Linear(dim, output_dim, bias=False, device=device, dtype=dtype)

    def forward(self, states, timesteps, mask):
        source = (states + comfy.ops.cast_to_input(self.layer_embeddings, states)).flatten(1, 2)
        mask = mask.repeat(1, 1, 1, states.shape[1])
        time = self.time_mlp(sinusoidal_timestep_embedding(timesteps, self.dim).to(states.dtype))
        queries = comfy.ops.cast_to_input(self.query_tokens, states).expand(states.shape[0], -1, -1)
        for block in self.blocks:
            queries = block(queries, source, time, mask)
        return self.output_projection(self.output_norm(queries))


class QualityAnchor(nn.Module):
    """One cross-attention per block of the native adapter, on a learned mix of the Qwen3.5 layers."""

    def __init__(self, num_blocks, model_dim, num_heads, source_dim, num_layers, device=None, dtype=None, operations=None):
        super().__init__()
        self.query_norms = nn.ModuleList([operations.RMSNorm(model_dim, eps=1e-6, device=device, dtype=dtype) for _ in range(num_blocks)])
        self.source_norms = nn.ModuleList([operations.RMSNorm(source_dim, eps=1e-6, device=device, dtype=dtype) for _ in range(num_blocks)])
        self.semantic_attentions = nn.ModuleList([
            Attention(model_dim, source_dim, num_heads, model_dim // num_heads, device=device, dtype=dtype, operations=operations) for _ in range(num_blocks)
        ])
        self.layer_mix_logits = nn.Parameter(torch.empty(num_blocks, num_layers, device=device, dtype=dtype))

    def mixed_source(self, states, index):
        mix = comfy.model_management.cast_to(self.layer_mix_logits[index], torch.float32, states.device).softmax(dim=-1).to(states.dtype)
        return sum(state * weight for state, weight in zip(states.unbind(1), mix))


class SemanticConnector(nn.Module):
    """Runs Anima's native text adapter with two extra cross-attentions to Qwen3.5 after each of its blocks."""

    def __init__(self, num_blocks, model_dim, num_heads, source_dim, num_layers, num_queries, resampler_blocks, resampler_dim, resampler_heads, mlp_hidden_dim,
                 device=None, dtype=None, operations=None):
        super().__init__()
        self.quality_anchor = QualityAnchor(num_blocks, model_dim, num_heads, source_dim, num_layers, device=device, dtype=dtype, operations=operations)
        self.semantic_resampler = TimestepAwareSemanticResampler(source_dim, model_dim, num_layers, num_queries, resampler_blocks, resampler_dim, resampler_heads, mlp_hidden_dim,
                                                                 device=device, dtype=dtype, operations=operations)
        self.v2_query_norms = nn.ModuleList([operations.RMSNorm(model_dim, eps=1e-6, device=device, dtype=dtype) for _ in range(num_blocks)])
        self.v2_semantic_norms = nn.ModuleList([operations.RMSNorm(model_dim, eps=1e-6, device=device, dtype=dtype) for _ in range(num_blocks)])
        self.v2_attentions = nn.ModuleList([
            Attention(model_dim, model_dim, num_heads, model_dim // num_heads, device=device, dtype=dtype, operations=operations) for _ in range(num_blocks)
        ])

    def forward(self, llm_adapter, timesteps, qwen3, qwen35, qwen35_mask, t5xxl_ids, t5xxl_weights):
        """`qwen35` holds the hidden layers as [batch, layer, token, width]. The adapter belongs to the Anima model, so LoRAs on it count."""
        mask = qwen35_mask.to(torch.bool)[:, None, None, :]
        bank = self.semantic_resampler(qwen35, timesteps, mask)
        x = llm_adapter.in_proj(llm_adapter.embed(t5xxl_ids, out_dtype=qwen3.dtype))
        query_rope, native_rope, anchor_rope, bank_rope = [
            llm_adapter.rotary_emb(x, torch.arange(tokens, device=x.device).unsqueeze(0)) for tokens in (x.shape[1], qwen3.shape[1], qwen35.shape[2], bank.shape[1])
        ]
        anchor = self.quality_anchor
        for i, block in enumerate(llm_adapter.blocks):
            x = block(x, qwen3, position_embeddings=query_rope, position_embeddings_context=native_rope)
            x = x + anchor.semantic_attentions[i](anchor.query_norms[i](x), mask=mask, context=anchor.source_norms[i](anchor.mixed_source(qwen35, i)),
                                                  position_embeddings=query_rope, position_embeddings_context=anchor_rope)
            x = x + self.v2_attentions[i](self.v2_query_norms[i](x), context=self.v2_semantic_norms[i](bank),
                                          position_embeddings=query_rope, position_embeddings_context=bank_rope)
        out = llm_adapter.norm(llm_adapter.out_proj(x)) * t5xxl_weights
        if out.shape[1] < 512:
            out = F.pad(out, (0, 0, 0, 512 - out.shape[1]))
        return out
