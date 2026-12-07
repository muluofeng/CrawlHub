// 任务表单「评论」区最上面的一句话：按当前设置说清楚这次会怎么抓评论，跟着设置实时变。
// 判断规则和插件里的 agent/sdk/gate.py 保持一致。
import type { PluginMeta } from "./api";

const num = (v: unknown) => { const n = Number(v); return Number.isFinite(n) ? n : 0; };
const isOn = (v: unknown) => v === true || v === "true" || v === 1;

export function rankLabel(v: unknown): string {
  const t = String(v ?? "").trim();
  if (t.endsWith("%")) return `前 ${t}`;
  return t && num(t) > 0 ? `前 ${num(t)} 个` : "前 30%";
}

export function commentSummary(meta: PluginMeta | undefined, p: Record<string, unknown>): string {
  const noun = meta?.noun ?? "内容";
  const mode = String(p.mode ?? "");
  const listMode = mode === "search" || mode === "creator";
  const per = mode === "search" ? "每个关键词" : "每个账号";
  const maxC = num(p.max_comments);
  const head = listMode && p.max_items !== undefined ? `${per}最多采 ${num(p.max_items)} 个${noun}，` : "";
  if (maxC <= 0) return `${head}不抓评论。`;

  let who = `每个${noun}都抓评论`;
  if (!listMode && meta?.params?.comment_gate_mode) who = `你指定的${noun}都会抓评论`;
  else if (listMode) {
    let kind = String(p.comment_gate_mode ?? "all");
    const minC = num(p.comment_min_comments), minL = num(p.comment_min_likes);
    if (kind === "value" && !minC && !minL) kind = "all";
    if (kind === "rank")
      who = `其中互动（点赞 + 评论）最高的${rankLabel(p.comment_rank_top)} 才抓评论，其余不抓（列表翻完后再挑）`;
    else if (kind === "value") {
      const conds = [minC ? `${noun}评论数 ≥ ${minC}` : "", minL ? `${noun}点赞数 ≥ ${minL}` : ""].filter(Boolean);
      who = `${conds.join(p.comment_gate_logic === "all" ? " 并且 " : " 或者 ")} 的才抓评论`;
    } else who = `采到的${noun}都抓评论`;
  }
  const sub = !("with_sub_comments" in p) ? "" : isOn(p.with_sub_comments)
    ? `，每条评论再抓最多 ${num(p.max_sub_comments) || "不限"} 条回复` : "，不抓回复";
  const keep = num(p.comment_keep_min_likes) > 0 ? `；抓回来的评论只保存点赞 ≥ ${num(p.comment_keep_min_likes)} 的` : "";
  return `${head}${who}，每个最多抓 ${maxC} 条评论${sub}${keep}。`;
}
