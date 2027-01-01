import { app } from "../../scripts/app.js";
import { api } from "../../scripts/api.js";
import { followModel } from "./animafit.js";
import { followLibrary, libraryWidget } from "./librarywidget.js";
import { libraryStatus, readStack, snapshotOf, stackRows } from "./stackstate.js";
import "./styles.js";

const NODE = "MooBoxLoraStackLoader";

// Tells MooBox LM that the stack was taken into a node (its "last used" time). The node never waits for it and works the same when it fails.
async function noteUsed(id) {
  try {
    await api.fetchApi(`/lm/stacks/${encodeURIComponent(id)}/used`, { method: "POST", headers: { "X-LM-Client": "moobox-canvas" } });
  } catch {
    // Only the sort order "Last used" of MooBox LM misses this use.
  }
}

const stackWidget = (node, name) => libraryWidget(node, name, {
  noun: "Preset Stack", page: "stacks", key: "stack", empty: "This Preset Stack is empty.",
  read: readStack, status: libraryStatus, rows: stackRows, taken: noteUsed,
  take: (stack) => ({ snapshot: snapshotOf(stack) }),
});

app.registerExtension({
  name: "MooBox.LoraStack",
  getCustomWidgets() {
    return { MOOBOX_LORASTACK: stackWidget };
  },
  beforeRegisterNodeDef(type, data) {
    if (data.name !== NODE) return;
    followModel(type, "stack");
    const created = type.prototype.onNodeCreated;
    type.prototype.onNodeCreated = function () {
      created?.apply(this, arguments);
      this.setSize([Math.max(this.size[0], 320), this.size[1]]);
    };
    followLibrary(type, "stack");
  },
});
