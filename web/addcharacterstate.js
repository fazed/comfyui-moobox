// Pure logic of "Add to character…": the pictures of a node's last run and the outfit the dialog starts at.
export const ROLES = [["sheet", "Character sheet"], ["face", "Face"], ["full_body", "Full body"], ["other", "Other"]];

// What a character takes; the last run of a node can also hold video or sound.
const PICTURE = /\.(png|jpe?g|webp)$/i;

const samePicture = (a, b) => a.filename === b.filename && a.subfolder === b.subfolder && a.type === b.type;

// The picture of ComfyUI's own preview that is enlarged, by its address: in Nodes 2.0 `imgs` holds only that one, and its index can be that of an earlier run.
function enlargedFile(node) {
  const src = node.imageIndex == null ? "" : (node.imgs?.length === 1 ? node.imgs[0] : node.imgs?.[node.imageIndex])?.src;
  if (!src) return null;
  const query = new URL(src, "http://localhost").searchParams;
  return { filename: query.get("filename"), subfolder: query.get("subfolder") ?? "", type: query.get("type") ?? "output" };
}

// The still pictures in `output` (the entry of the node in app.nodeOutputs) and the index of the one that is shown, -1 when the node shows several.
export function lastPictures(node, output) {
  const files = output?.previews ?? output?.images;
  if (!Array.isArray(files) || output.animated?.some?.(Boolean)) return { pictures: [], shown: -1 };
  const pictures = files.map((file) => ({ filename: file?.filename ?? file?.name ?? "", subfolder: file?.subfolder ?? "", type: file?.type ?? "output" }))
    .filter((file) => PICTURE.test(file.filename));
  if (pictures.length < 2) return { pictures, shown: pictures.length - 1 };
  if (node.enlargedImage) return { pictures, shown: node.enlargedImage() };
  const enlarged = enlargedFile(node);
  return { pictures, shown: enlarged ? pictures.findIndex((file) => samePicture(file, enlarged)) : -1 };
}

// A sheet or a face is usually about the character, the other pictures show what it wears.
export function suggestedOutfit(character, role) {
  if (role === "sheet" || role === "face") return "";
  return character.outfits.some((outfit) => outfit.id === character.default_outfit) ? character.default_outfit : "";
}
