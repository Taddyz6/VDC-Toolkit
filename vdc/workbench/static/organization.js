// The server derives the department and checks both assignments at submission.
import { el, field, select } from "./ui.js";

export function organizationInput(org, parent, incoming, reviewer, change) {
  if (!org) return null;
  const groups = org.scopes;
  const assigned = parent?.authority?.scope || incoming?.scope;
  const initial = assigned || (groups.length === 1 ? groups[0].id : "");
  const choices = groups.map((g) => [g.id, g.name + " · " + g.id]);
  if (groups.length > 1) choices.unshift(["", "请选择授权范围"]);
  const scope = select(Object.fromEntries(choices), initial);
  scope.id = "org-scope";
  scope.disabled = Boolean(parent?.authority);
  const note = el("p", "note");
  const box = el(
    "section",
    "org-intake",
    field("所属部门", el("strong", "fixed-id", org.department)),
    field("企业授权范围", scope),
    note,
  );
  function sync() {
    const selected = groups.find((g) => g.id === scope.value);
    const allowed = selected?.compliance || [];
    const prior = reviewer.value;
    reviewer.replaceChildren();
    if (allowed.length !== 1) reviewer.add(new Option(selected ? "请选择复核人" : "请先选授权范围", ""));
    for (const name of allowed) reviewer.add(new Option(name, name));
    reviewer.disabled = !selected;
    if (allowed.includes(prior)) reviewer.value = prior;
    note.textContent = selected
      ? "仅汇总本授权范围内已处理的批次。" +
        (selected.read_totals
          ? "你可以在自己已处理的任务中核对并采用汇总值。"
          : "本账号仅提交本批数据，不能查看其他部门的汇总。")
      : "请选择本批数据获准参与的统计范围。复核人随授权范围更新。";
  }
  sync();
  scope.onchange = () => {
    sync();
    change();
  };
  return { box, scope };
}
