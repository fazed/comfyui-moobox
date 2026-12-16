import { app } from "../../scripts/app.js";
import { api } from "../../scripts/api.js";
import { managerAvailable } from "./bridge.js";
import { closeOverlay, embedLink, embedUrl, mountPanel, overlayAt, panelAt, toggleOverlay } from "./embedpanel.js";
import { BUTTON_MODES, REOPEN_MODES, buttonMode, toggleMenu } from "./launchermenu.js";
import { managerAppUrl } from "./modernui.js";
import "./styles.js";

const TITLE = "MooBox LM";
const OPTIONS = "MooBox LM: more ways to open";
const TAB = "moobox-lm";
const BUTTON_SETTING = "MooBox.Manager.Button";
const REOPEN_SETTING = "MooBox.Manager.Reopen";
const OPEN_WORKFLOW = "moobox_lm.open_workflow";

// Whether MooBox LM stays as it was left when its panel or overlay closes; the other value starts it anew every time.
const keepApp = () => app.ui.settings.getSettingValue(REOPEN_SETTING) !== REOPEN_MODES[1];
const frameUrl = () => embedUrl(import.meta.url, !keepApp());

const openTab = () => window.open(managerAppUrl(import.meta.url), "_blank", "noopener");

// A workflow the manager opens in this tab lands on the canvas behind the overlay, so the overlay makes way for it. The
// listener exists only while the overlay is open.
const overlayClosed = () => api.removeEventListener(OPEN_WORKFLOW, closeOverlay);

function toggleOverlayHere() {
  if (toggleOverlay(frameUrl(), keepApp(), overlayClosed)) api.addEventListener(OPEN_WORKFLOW, closeOverlay);
}

// The sidebar panel sits behind an open overlay, so the overlay closes first.
function toggleSidebar() {
  closeOverlay();
  app.extensionManager.sidebarTab?.toggleSidebarTab?.(TAB);
}

// One way to open the manager per value of the button setting, in the order of BUTTON_MODES.
const WAYS = {
  Overlay: { label: "Overlay on the canvas", run: toggleOverlayHere },
  Sidebar: { label: "Sidebar panel", run: toggleSidebar },
  "New tab": { label: "New browser tab", run: openTab },
};
const defaultMode = () => buttonMode(app.ui.settings.getSettingValue(BUTTON_SETTING));
const openManager = () => WAYS[defaultMode()].run();

// A link from a node to one page of MooBox LM (href: its lm-ui/ or open-manager.html address) opens the way the button
// setting says: the overlay or the sidebar panel with a new frame at that page, or a browser tab.
export function openManagerLink(href) {
  const mode = defaultMode();
  if (mode === "New tab") window.open(href, "_blank", "noopener");
  else if (mode === "Sidebar") {
    if (!panelAt(embedLink(href), frameUrl(), keepApp())) app.extensionManager.sidebarTab?.toggleSidebarTab?.(TAB);
  } else if (overlayAt(embedLink(href), frameUrl(), keepApp(), overlayClosed)) api.addEventListener(OPEN_WORKFLOW, closeOverlay);
}

// An anchor to MooBox LM keeps its href for a middle, Ctrl, Cmd or Shift click and its menu; a plain click follows the
// button setting. before runs first when the overlay or panel takes the click, for a dialog that would cover it.
export function followButtonSetting(link, before) {
  link.addEventListener("click", (event) => {
    if (event.button !== 0 || event.ctrlKey || event.metaKey || event.shiftKey || event.altKey || defaultMode() === "New tab") return;
    event.preventDefault();
    before?.();
    openManagerLink(link.href);
  });
}

// ComfyUI passes the click to an action bar button; without it the menu hangs below the action bar.
function showOptions(event) {
  const pressed = event?.currentTarget ?? event?.target;
  const anchor = pressed?.getBoundingClientRect ? pressed : document.querySelector(".actionbar-container");
  const current = defaultMode();
  toggleMenu(anchor ?? null, BUTTON_MODES.map((mode) => ({ ...WAYS[mode], note: mode === current ? "default" : "" })));
}

// The classic menu (Comfy.UseNewMenu = Disabled) hides the action bar, so it gets plain buttons of its own.
function classicButtons() {
  const group = document.createElement("span");
  group.className = "mb-launcher-group";
  const button = document.createElement("button");
  button.type = "button";
  button.className = "mb-launcher";
  button.title = TITLE;
  const icon = document.createElement("i");
  icon.className = "mb-logo";
  button.append(icon, TITLE);
  button.addEventListener("click", openManager);
  const options = document.createElement("button");
  options.type = "button";
  options.className = "mb-launcher mb-launcher-options";
  options.title = OPTIONS;
  options.setAttribute("aria-label", OPTIONS);
  options.setAttribute("aria-haspopup", "menu");
  const chevron = document.createElement("i");
  chevron.className = "mb-chevron";
  options.append(chevron);
  options.addEventListener("click", showOptions);
  group.append(button, options);
  return group;
}

// ComfyUI calls destroy when the sidebar panel closes.
let removePanel = null;

// The action bar reads actionBarButtons only when an extension registers, so everything is registered once the manager
// probe found MooBox LM; without the manager (MOOBOX_MANAGER=0) there is no button, panel, command or setting.
app.registerExtension({
  name: "MooBox.Launcher",
  setup() {
    void managerAvailable().then((found) => {
      if (!found) return;
      app.ui.menuContainer.append(classicButtons());
      app.registerExtension({
        name: "MooBox.Launcher.Button",
        settings: [{
          id: BUTTON_SETTING, category: ["MooBox", "MooBox LM", "Top bar button"], name: "The MooBox LM button opens",
          tooltip: "Overlay shows the manager on top of the canvas, Sidebar shows it next to the canvas and New tab opens it in a browser tab of its own. Links to MooBox LM on nodes open the same way. The arrow next to the button always offers all three.",
          type: "combo", options: BUTTON_MODES, defaultValue: BUTTON_MODES[0],
        }, {
          id: REOPEN_SETTING, category: ["MooBox", "MooBox LM", "Reopening"], name: "When the overlay or sidebar panel opens again",
          tooltip: "Continue where I left off keeps MooBox LM as you left it: the page, search, filters, scroll position and open dialogs. It then stays in memory while it is closed. Start on the home page closes MooBox LM with its panel and opens it anew every time.",
          type: "combo", options: REOPEN_MODES, defaultValue: REOPEN_MODES[0],
        }],
        commands: [
          { id: "MooBox.Manager.ToggleOverlay", label: "Toggle MooBox LM overlay", function: toggleOverlayHere },
          { id: "MooBox.Manager.OpenTab", label: "Open MooBox LM in a new browser tab", function: openTab },
        ],
        actionBarButtons: [
          { icon: "mb-logo", tooltip: TITLE, onClick: openManager },
          { icon: "mb-chevron", tooltip: OPTIONS, onClick: showOptions },
        ],
      });
      app.extensionManager.registerSidebarTab({
        id: TAB, icon: "mb-logo", title: TITLE, tooltip: "MooBox LM model library", type: "custom",
        render: (el) => {
          removePanel = mountPanel(el, frameUrl(), keepApp());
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
