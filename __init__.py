from comfy_api.latest import ComfyExtension

from .agent_nodes import NodeGuide
from .compare import MooBoxImageCompare, MooBoxPreviewImage, MooBoxPreviewImages
from .loaders import MooBoxCheckpointLoader, MooBoxCombinedLoader, MooBoxDiffusionModelLoader
from .nodes import MooBoxAnimaPrompt, MooBoxAnimaToIllustrious, MooBoxCharacter, MooBoxCharacterImage, MooBoxGroupsToggle, MooBoxIllustriousResolution, MooBoxIllustriousTags, MooBoxImageSwitch, MooBoxImg2ImgPass, MooBoxKrea2ModelSampling, MooBoxLoraLoader, MooBoxLoraStackLoader, MooBoxLoraTriggers, MooBoxPromptEncode, MooBoxSeeds, MooBoxStudioImage, MooBoxTagPrompt, MooBoxTagTextPrompt, MooBoxTriggerWords, MooBoxTwoStageSampler, MooBoxUnionControlNetStack, MooBoxUpscaleRefine, MooBoxWildcards
from .save_image import MooBoxSaveImage, MooBoxSaveImageSimple
from . import routes
from .manager import offer_nodes
from .schedulers import inject_schedulers

WEB_DIRECTORY = "./web"
inject_schedulers()


class MooBox(ComfyExtension):
    async def get_node_list(self):
        return [MooBoxLoraLoader, MooBoxTriggerWords, MooBoxLoraTriggers, MooBoxLoraStackLoader, MooBoxImageCompare, MooBoxCharacter, MooBoxCharacterImage, MooBoxStudioImage, MooBoxTagPrompt, MooBoxTagTextPrompt, MooBoxIllustriousTags, MooBoxAnimaPrompt, MooBoxAnimaToIllustrious, MooBoxPromptEncode, MooBoxSeeds, MooBoxGroupsToggle, MooBoxImageSwitch, MooBoxImg2ImgPass, MooBoxUnionControlNetStack, MooBoxUpscaleRefine, MooBoxKrea2ModelSampling, MooBoxTwoStageSampler, MooBoxPreviewImages, MooBoxPreviewImage, MooBoxIllustriousResolution, MooBoxSaveImage, MooBoxSaveImageSimple, MooBoxWildcards, MooBoxCheckpointLoader, MooBoxDiffusionModelLoader, MooBoxCombinedLoader]


async def comfy_entrypoint():
    pack = MooBox()
    offer_nodes(NodeGuide(await pack.get_node_list()))
    return pack
