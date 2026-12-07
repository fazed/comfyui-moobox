import { app } from "../../scripts/app.js";
import { api } from "../../scripts/api.js";
import { managerAvailable } from "./bridge.js";
import { BUTTON_MODES, closeOverlay, embedUrl, mountPanel, opensOverlay, toggleOverlay } from "./embedpanel.js";
import { managerAppUrl } from "./modernui.js";
import "./styles.js";

const TITLE = "MooBox LM";
const TAB = "moobox-lm";
const BUTTON_SETTING = "MooBox.Manager.Button";
const OPEN_WORKFLOW = "moobox_lm.open_workflow";
const openTab = () => window.open(managerAppUrl(import.meta.url), "_blank", "noopener");

// A workflow the manager opens in this tab lands on the canvas behind the overlay, so the overlay makes way for it. The
// listener exists only while the overlay is open.
function toggle() {
  const opened = toggleOverlay(embedUrl(import.meta.url), () => api.removeEventListener(OPEN_WORKFLOW, closeOverlay));
  if (opened) api.addEventListener(OPEN_WORKFLOW, closeOverlay);
}

const openManager = () => (opensOverlay(app.ui.settings.getSettingValue(BUTTON_SETTING)) ? toggle() : openTab());

// The classic menu (Comfy.UseNewMenu = Disabled) hides the action bar, so it gets a plain button of its own.
function classicButton() {
  const button = document.createElement("button");
  button.type = "button";
  button.className = "mb-launcher";
  button.title = TITLE;
  const icon = document.createElement("i");
  icon.className = "mb-logo";
  button.append(icon, TITLE);
  button.addEventListener("click", openManager);
  return button;
}

// The sidebar panel holds one frame; ComfyUI calls destroy when the panel closes.
let removePanel = null;

// The action bar reads actionBarButtons only when an extension registers, so everything is registered once the manager
// probe found MooBox LM; without the manager (MOOBOX_MANAGER=0) there is no button, panel, command or setting.
app.registerExtension({
  name: "MooBox.Launcher",
  setup() {
    void managerAvailable().then((found) => {
      if (!found) return;
      app.ui.menuContainer.append(classicButton());
      app.registerExtension({
        name: "MooBox.Launcher.Button",
        settings: [{
          id: BUTTON_SETTING, category: ["MooBox", "MooBox LM", "Top bar button"], name: "The MooBox LM button opens",
          tooltip: "Overlay shows the manager on top of the canvas; New tab opens it in a browser tab of its own.",
          type: "combo", options: BUTTON_MODES, defaultValue: BUTTON_MODES[0],
        }],
        commands: [
          { id: "MooBox.Manager.ToggleOverlay", label: "Toggle MooBox LM overlay", function: toggle },
          { id: "MooBox.Manager.OpenTab", label: "Open MooBox LM in a new browser tab", function: openTab },
        ],
        actionBarButtons: [{ icon: "mb-logo", tooltip: TITLE, onClick: openManager }],
      });
      app.extensionManager.registerSidebarTab({
        id: TAB, icon: "mb-logo", title: TITLE, tooltip: "MooBox LM model library", type: "custom",
        render: (el) => {
          removePanel = mountPanel(el, embedUrl(import.meta.url));
          return removePanel;
        },
        destroy: () => {
          removePanel?.();
          removePanel = null;
        },
      });
    });
  },
});
