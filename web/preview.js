import { app } from "../../scripts/app.js";
import { api } from "../../scripts/api.js";
import { glyph } from "./icons.js";
import { counterText, outputKey, stepIndex, viewPath } from "./previewstate.js";
import "./styles.js";

function element(tag, className, text) {
  const el = document.createElement(tag);
  if (className) el.className = className;
  if (text !== undefined) el.textContent = text;
  return el;
}

const imageUrl = (file, thumbnail) => api.apiURL(viewPath(file, thumbnail));

function previewWidget(node) {
  let files = [];
  let index = 0;
  let enlarged = false;
  const root = element("div", "mb mb-images");
  const bar = element("div", "mb-images-bar");
  const counter = element("span", "mb-badge mb-images-counter");
  const stage = element("div", "mb-images-stage");
  const img = element("img");
  const size = element("span", "mb-badge mb-images-size");
  const grid = element("div", "mb-images-grid");
  const empty = element("div", "mb-empty mb-images-empty", "Run the workflow to preview the connected images.");
  const button = (icon, title, onClick) => {
    const el = element("button", "mb-btn");
    el.type = "button";
    el.title = title;
    el.setAttribute("aria-label", title);
    el.append(glyph(icon));
    el.addEventListener("click", onClick);
    return el;
  };
  const step = (delta) => () => { index = stepIndex(index, delta, files.length); show(); };
  const back = button("grid", "Show all images", () => { enlarged = false; show(); });
  bar.append(back, button("prev", "Previous image", step(-1)), counter, button("next", "Next image", step(1)));
  stage.append(img, empty, size);
  root.append(bar, stage, grid);

  const show = () => {
    const thumbnails = files.length > 1 && !enlarged;
    counter.textContent = counterText(index, files.length);
    bar.style.display = files.length > 1 && enlarged ? "" : "none";
    stage.style.display = thumbnails ? "none" : "";
    grid.style.display = thumbnails ? "" : "none";
    empty.style.display = files.length ? "none" : "";
    img.style.display = size.style.display = files.length ? "" : "none";
    if (files.length && !thumbnails) img.src = imageUrl(files[index]);
    else if (!files.length) size.textContent = "";
  };
  const fillGrid = () => {
    grid.replaceChildren(...files.map((file, i) => {
      const cell = button("", `Image ${i + 1}`, () => { index = i; enlarged = true; show(); });
      cell.className = "mb-images-thumb";
      const thumb = element("img");
      thumb.loading = "lazy";
      thumb.src = imageUrl(file, true);
      cell.replaceChildren(thumb);
      return cell;
    }));
  };
  img.addEventListener("load", () => { size.textContent = `${img.naturalWidth} × ${img.naturalHeight}`; stage.style.setProperty("--mb-ratio", img.naturalWidth / img.naturalHeight); });
  root.addEventListener("pointerdown", (event) => event.stopPropagation());
  grid.addEventListener("wheel", (event) => { if (grid.scrollHeight > grid.clientHeight) event.stopPropagation(); });
  node.addDOMWidget("preview", "custom", root, { serialize: false, hideInPanel: true });
  // New nodes start large enough to show an image. No minimum: it would stretch smaller saved sizes on load.
  node.setSize([Math.max(node.size[0], 400), Math.max(node.size[1], 460)]);
  show();
  // For "Add to character…": the index of the enlarged image, -1 while the thumbnails show.
  node.enlargedImage = () => (enlarged ? index : -1);
  return (images) => { files = images; index = 0; enlarged = images.length === 1; fillGrid(); show(); };
}

app.registerExtension({
  name: "MooBox.PreviewImages",
  beforeRegisterNodeDef(type, data) {
    if (data.name !== "MooBoxPreviewImages" && data.name !== "MooBoxPreviewImage") return;
    const created = type.prototype.onNodeCreated;
    type.prototype.onNodeCreated = function () {
      created?.apply(this, arguments);
      this.showImages = previewWidget(this);
    };
    // Undo and other graph reloads recreate the node: show the images of the last run again.
    const configured = type.prototype.onConfigure;
    type.prototype.onConfigure = function () {
      configured?.apply(this, arguments);
      const output = app.nodeOutputs[outputKey(this)];
      if (output?.previews) this.showImages(output.previews);
    };
    const executed = type.prototype.onExecuted;
    type.prototype.onExecuted = function (message) {
      executed?.apply(this, arguments);
      if (message.previews) this.showImages(message.previews);
    };
  },
});
