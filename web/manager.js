import { modernLoraPath } from "./modernui.js";

function modelKey(value) {
  return String(value || "").replaceAll("\\", "/").replace(/\.(safetensors|ckpt|pt|bin)$/i, "").replace(/\/+$/, "");
}

export function managerMatches(models, name) {
  const matching = (wanted) => models.filter((model) => {
    const paths = [model.file_path, [model.folder, model.file_name].filter(Boolean).join("/")];
    return paths.some((path) => {
      const key = modelKey(path).toLowerCase();
      return key === wanted || key.endsWith("/" + wanted);
    });
  });
  const wanted = modelKey(name).toLowerCase();
  const found = matching(wanted);
  // The saved folder can be that of another system.
  return found.length ? found : matching(wanted.split("/").pop());
}

export async function openManagerPage() {
  const base = new URL("../../", import.meta.url);
  const query = new URLSearchParams(window.location.search);
  // In the frame of the overlay or sidebar panel (embed=1) the web app opens in embed mode too, and every step replaces
  // the frame's page so the history of the ComfyUI tab stays as it was.
  const embed = query.get("embed") === "1";
  const appUrl = (path) => {
    const url = new URL(path, base);
    if (embed) url.searchParams.set("embed", "1");
    return url.href;
  };
  const library = appUrl("lm-ui/loras");
  const name = query.get("name");
  if (!name) { window.location.replace(library); return; }
  const status = document.getElementById("status");
  const choices = document.getElementById("choices");
  const libraryLink = document.getElementById("library");
  libraryLink.href = library;
  if (embed) libraryLink.addEventListener("click", (event) => { event.preventDefault(); window.location.replace(library); });
  status.textContent = `Finding ${name} in MooBox…`;
  const navigate = (model) => window.location.replace(appUrl(modernLoraPath(model.file_path)));
  try {
    const params = new URLSearchParams({ search: modelKey(name).split("/").pop(), search_modelname: "false", page_size: "100", page: "1" });
    const models = [];
    let pages = 1;
    for (let page = 1; page <= pages; page++) {
      params.set("page", page);
      const response = await fetch(new URL(`api/lm/loras/list?${params}`, base));
      if (!response.ok) throw new Error();
      const data = await response.json();
      models.push(...data.items);
      pages = data.total_pages || 1;
    }
    const matches = managerMatches(models, name);
    if (matches.length === 1) { navigate(matches[0]); return; }
    if (!matches.length) { status.textContent = "This LoRA is not indexed in MooBox yet. Open the library and rescan its model folder."; return; }
    status.textContent = "Several files have this name. Choose the one you want to open:";
    for (const model of matches) {
      const choice = document.createElement("button");
      choice.type = "button";
      choice.textContent = model.file_path || [model.folder, model.file_name].filter(Boolean).join("/");
      choice.addEventListener("click", () => navigate(model));
      choices.append(choice);
    }
  } catch {
    status.textContent = "MooBox LM is not running. Start ComfyUI without MOOBOX_MANAGER=0.";
  }
}
