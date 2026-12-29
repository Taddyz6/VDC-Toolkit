import { $ } from "./ui.js";

// Move the same controls into the modal on narrow screens. Visibility, unread
// counts and disabled states still belong to the authenticated workbench.
export function navigation() {
  const drawer = $("nav-drawer"),
    menu = $("menu"),
    controls = $("controls"),
    compact = matchMedia("(max-width: 1100px)");
  function close() {
    if (drawer.open) drawer.close();
    $("nav-host").append(controls);
    menu.setAttribute("aria-expanded", "false");
  }
  menu.onclick = () => {
    drawer.append(controls);
    drawer.showModal();
    menu.setAttribute("aria-expanded", "true");
  };
  $("menu-close").onclick = close;
  drawer.oncancel = close;
  drawer.onclick = (event) => {
    if (event.target === drawer && event.clientX < drawer.getBoundingClientRect().left) close();
  };
  controls.addEventListener(
    "click",
    (event) => {
      if (drawer.open && event.target.closest("button")) close();
    },
    true,
  );
  compact.onchange = () => {
    if (!compact.matches && drawer.open) close();
  };

  function expand(open) {
    $("task-toggle").setAttribute("aria-expanded", String(open));
    $("task-toggle").querySelector("span").textContent = open ? "收起" : "展开";
  }
  $("task-toggle").onclick = () => expand($("task-toggle").getAttribute("aria-expanded") !== "true");
  const kinds = [...$("task-search").querySelectorAll("input[type=checkbox]")];
  return {
    show() {
      $("local-label").hidden = true;
      menu.hidden = controls.hidden = false;
    },
    select(mode) {
      const active =
        { create: "new", grading: "grade", evaluation: "evaluate", alerts: "alerts", audit: "audit" }[mode] ||
        "home";
      for (const button of $("navigation").children) {
        if (button.id === active) button.setAttribute("aria-current", "page");
        else button.removeAttribute("aria-current");
      }
    },
    types(includeScale) {
      $("filter-scale").hidden = !includeScale;
      if (!includeScale) $("filter-scale").querySelector("input").checked = false;
      return kinds.filter((field) => field.checked).map((field) => field.value);
    },
    results(focus) {
      expand(true);
      $("tasks").scrollTop = 0;
      if (focus) {
        $("tasks").focus({ preventScroll: true });
        $("task-list").scrollIntoView({ block: "nearest" });
      }
    },
    reset() {
      $("task-search").reset();
      $("tasks").scrollTop = 0;
    },
  };
}
