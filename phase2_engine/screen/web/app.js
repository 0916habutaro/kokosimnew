// 正式な画面（game_definition.md §9、ADR-044）。
// データは Python の ScreenApi（window.pywebview.api）からだけ読む。
// 日付を進めている間は progress() 以外を呼ばない。
"use strict";

const STOP_MESSAGES = {
  big_scene: "大きな場面の前で止まりました",
  match_day: "次の試合日になりました",
  competition_end: "大会が終わりました",
};
const DOW = ["日", "月", "火", "水", "木", "金", "土"];
const SEGMENTS = [["", "すべて"], ["spring", "春"], ["summer", "夏"], ["autumn", "秋"]];
const LEVELS = [["", "すべて"], ["national", "全国"], ["regional", "地区"], ["local", "都道府県"]];

const state = {
  page: "today",
  header: null,
  menu: [],
  busy: false,
  noSession: false, // 起動時にセーブを選ぶ前
  competitions: { filter: { year: "", segment: "", level: "", status: "", pref: "" }, view: null },
  // more：成績の表の「詳しく」、showSubs：経過に選手交代も出す（画面の状態だけ。保存しない）
  // competition・closed：試合の一覧の大会の絞り込みと閉じた大会の枠
  matches: { date: "", detail: null, tab: "progress", more: false, showSubs: false, competition: "", closed: [] },
  schools: {
    data: null, view: [], filter: { pref: "", owner: "", result: "", name: "" },
    sortKey: "pref", sortDir: 1, selected: null, detail: null, tab: "overview",
    player: null, // 選手の画面（学校ID・選手ID）
    coach: null, // 監督の画面（永久監督ID・戻り先）
  },
  recordsTab: "year",
  recordsBest8: {},
  recordsEntrants: {},
  recordsPlayers: {}, // 個人の記録の絞り込み（view は「部門の上位」か「達成の記録」）
  recordsRankings: {}, // ランキングの絞り込みと並べ方（view は「学校別」か「都道府県別」）
  abilityRankings: {}, // 能力ランキングの絞り込み（view は「チーム」か「選手」、team_view は表の種類）
  bracket: null,
  zoom: 1,
};

const $ = (id) => document.getElementById(id);
const api = () => window.pywebview.api;

function esc(value) {
  return String(value ?? "").replace(/[&<>"']/g, (c) => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
  })[c]);
}

function svgEl(tag, attrs = {}, text) {
  const node = document.createElementNS("http://www.w3.org/2000/svg", tag);
  for (const [key, value] of Object.entries(attrs)) node.setAttribute(key, value);
  if (text !== undefined && text !== null) node.textContent = text;
  return node;
}

// 画面の中の日付はこの関数だけで作る。「8月11日（火）」、年をまたぐ表（監督の在任・大会実績）は
// year で「2026年8月11日」。today なら今日の日付を「今日」と書く
function fmtDate(iso, { year = false, today = false, weekday = true } = {}) {
  if (!iso) return "";
  if (today && state.header && iso === state.header.date) return "今日";
  const [y, m, d] = iso.slice(0, 10).split("-").map(Number);
  if (year) return `${y}年${m}月${d}日`;
  if (!weekday) return `${m}月${d}日`;
  return `${m}月${d}日（${DOW[new Date(y, m - 1, d).getDay()]}）`;
}

// 大会の季節の色（春＝紫紺、夏＝深紅、秋＝いちょう）のクラス。大会の季節（segment）か、なければ大会名から決める
function segClass(segment, name = "") {
  if (["spring", "summer", "autumn"].includes(segment)) return `seg-${segment}`;
  // 「夏・秋田大会」「…選手権秋田大会」を秋にしないように、夏から先に見る
  if (/^夏|選手権/.test(name)) return "seg-summer";
  if (/秋季|神宮/.test(name)) return "seg-autumn";
  return /春季|選抜/.test(name) ? "seg-spring" : "seg-winter";
}
const NATIONAL_NAME = /^(夏の甲子園|選抜|明治神宮)|全国高等学校野球選手権(記念)?大会$|選抜高等学校野球/;

// 校名。後ろの「（愛知）」「（石川1位）」は小さく添える
function teamParts(name) {
  const m = /^(.+?)（([^（）]+)）$/.exec(name || "");
  return m ? [m[1], m[2]] : [name || "", ""];
}
function teamHtml(name) {
  const [school, note] = teamParts(name);
  return `${esc(school)}${note ? `<small class="pref">${esc(note)}</small>` : ""}`;
}

function showToast(message, isError = false) {
  const toast = $("toast");
  toast.textContent = message;
  toast.classList.toggle("error", isError);
  toast.hidden = false;
  clearTimeout(showToast.timer);
  showToast.timer = setTimeout(() => { toast.hidden = true; }, 5000);
}

// Python を呼ぶ（日付を進めている間は呼ばない）
async function call(name, ...args) {
  if (state.busy) return null;
  const result = await api()[name](...args);
  if (result && result.error) {
    showToast(result.error, true);
    return null;
  }
  return result;
}

// ---- 上の帯とメニュー ----

function renderHeader(header) {
  state.header = header;
  const [y, m, d] = header.date.split("-").map(Number);
  $("date").textContent = `${m}月${d}日`;
  $("dow").textContent = `（${DOW[new Date(y, m - 1, d).getDay()]}）`;
  $("date-sub").textContent = y === header.school_year ? `${y}年度` : `${y}年 ${header.school_year}年度`;
  $("day-count").textContent = header.today_match_count ? `${header.today_match_count}試合` : "試合なし";
  // 帯の下の線はいまの季節の色
  $("top").className = `top seg-${m === 12 || m < 3 ? "winter" : m < 7 ? "spring" : m < 9 ? "summer" : "autumn"}`;
}

// 昼（明るい紙面）とナイター（暗い画面）。選んだほうはセーブのフォルダに覚える（ScreenApi.set_theme）
const THEME_ICONS = {
  day: '<svg viewBox="0 0 24 24"><path d="M20 14.5A8.5 8.5 0 1 1 9.5 4a7 7 0 0 0 10.5 10.5z"/></svg>',
  night: '<svg viewBox="0 0 24 24"><circle cx="12" cy="12" r="4.2"/><path d="M12 2.5V5M12 19v2.5M2.5 12H5M19 12h2.5M5.3 5.3L7 7M17 17l1.7 1.7M18.7 5.3L17 7M7 17l-1.7 1.7"/></svg>',
};
function applyTheme(theme) {
  state.theme = theme === "night" ? "night" : "day";
  document.documentElement.dataset.theme = state.theme;
  const button = $("btn-theme");
  button.innerHTML = THEME_ICONS[state.theme];
  button.title = state.theme === "day" ? "ナイター表示（暗い画面）にする" : "昼の表示（明るい画面）にする";
  button.setAttribute("aria-label", button.title);
}
async function toggleTheme() {
  applyTheme(state.theme === "day" ? "night" : "day");
  await call("set_theme", state.theme);
}

function renderMenu() {
  const menu = $("menu");
  menu.replaceChildren();
  for (const item of state.menu) {
    const button = document.createElement("button");
    button.type = "button";
    button.textContent = item.label;
    button.className = item.id === state.page ? "on" : "";
    if (item.id === state.page) button.setAttribute("aria-current", "page");
    button.disabled = state.noSession && item.id !== "saves";
    button.addEventListener("click", () => showPage(item.id));
    menu.append(button);
  }
}

function showPage(page) {
  if (state.busy) return;
  // いま開いている画面のメニューをもう一度押したら、詳細を閉じて一覧に戻る
  if (page === state.page) {
    if (page === "competitions") state.competitions.view = null;
    if (page === "matches") state.matches.detail = null;
    if (page === "schools") Object.assign(state.schools, { detail: null, player: null, coach: null });
  }
  state.page = page;
  renderMenu();
  renderPage();
}

// ---- 画面の行き来（上の帯の ‹ ›、マウスの「戻る」「進む」ボタン、Alt＋←／→） ----

const nav = { back: [], forward: [], current: null, restoring: false };

// いま開いている画面（メニュー・大会・試合・学校・年度など）
function location_() {
  return JSON.stringify({
    page: state.page,
    competition: state.competitions.view,
    matches: state.matches,
    school: state.schools.detail, tab: state.schools.tab, player: state.schools.player, coach: state.schools.coach,
    recordsYear: state.recordsYear || null,
    recordsTab: state.recordsTab, recordsBest8: state.recordsBest8, recordsEntrants: state.recordsEntrants,
    recordsPlayers: state.recordsPlayers, recordsRankings: state.recordsRankings,
    abilityRankings: state.abilityRankings,
  });
}

// 画面を描く前に呼ぶ。開く画面が変わったら、前の画面を「戻る」に積む
function recordLocation() {
  const here = location_();
  if (nav.restoring || here === nav.current) return;
  if (nav.current !== null) {
    nav.back.push(nav.current);
    if (nav.back.length > 100) nav.back.shift();
    nav.forward = [];
  }
  nav.current = here;
}

// 画面の中で決まった値（直近の試合日・年度など）を、いまの画面の記録に反映する
function refreshLocation() {
  nav.current = location_();
}

function goHistory(from, to) {
  if (state.busy || !from.length) return;
  to.push(nav.current);
  nav.current = from.pop();
  const saved = JSON.parse(nav.current);
  state.page = saved.page;
  state.competitions.view = saved.competition;
  state.matches = saved.matches;
  state.schools.detail = saved.school;
  state.schools.tab = saved.tab;
  state.schools.player = saved.player || null;
  state.schools.coach = saved.coach || null;
  state.recordsYear = saved.recordsYear;
  state.recordsTab = saved.recordsTab || "year";
  state.recordsBest8 = saved.recordsBest8 || {};
  state.recordsEntrants = saved.recordsEntrants || {};
  state.recordsPlayers = saved.recordsPlayers || {};
  state.recordsRankings = saved.recordsRankings || {};
  state.abilityRankings = saved.abilityRankings || {};
  nav.restoring = true;
  try {
    renderMenu();
    renderPage();
  } finally {
    nav.restoring = false;
  }
}

window.addEventListener("mouseup", (e) => {
  // 3＝戻る、4＝進む（マウスのサイドボタン）
  if (e.button !== 3 && e.button !== 4) return;
  e.preventDefault();
  if (e.button === 3) goHistory(nav.back, nav.forward);
  else goHistory(nav.forward, nav.back);
});
window.addEventListener("keydown", (e) => {
  if (e.key === "Enter" && e.target.matches?.("tr.click, .erow")) e.target.click();
  if (!e.altKey) return;
  if (e.key === "ArrowLeft") goHistory(nav.back, nav.forward);
  if (e.key === "ArrowRight") goHistory(nav.forward, nav.back);
});

function updateHistoryButtons() {
  $("btn-back").disabled = !nav.back.length;
  $("btn-forward").disabled = !nav.forward.length;
}

// 画面を描く。データを読む間は前の中身を残し（真っ暗・真っ白にしない）、時間がかかるときだけ薄くして上に線を出す
async function renderPage() {
  recordLocation();
  updateHistoryButtons();
  const content = $("content");
  const turn = renderPage.turn = (renderPage.turn || 0) + 1;
  const before = content.firstElementChild;
  const moved = renderPage.page !== state.page;
  content.classList.add("loading");
  try {
    await drawPage(content);
  } finally {
    if (turn === renderPage.turn) {
      content.classList.remove("loading");
      // 読めなかったとき、別の画面の中身を残さない
      if (moved && content.firstElementChild === before) {
        content.innerHTML = '<div class="empty">この画面を表示できませんでした。もう一度メニューから開いてください。</div>';
      }
      renderPage.page = state.page;
      // 押せる行はキーボードでも選べるようにする（Enter で開く）
      content.querySelectorAll("tr.click, .erow").forEach((row) => { row.tabIndex = 0; });
    }
  }
}

function drawPage(content) {
  const draw = {
    today: renderToday, competitions: renderCompetitions, matches: renderMatches, schools: renderSchools,
    records: renderRecords, ability_rankings: renderAbilityRankings, saves: renderSaves,
  }[state.page];
  return draw ? draw(content) : null;
}

// ---- 今日 ----

// 試合の1行（今日の画面・試合の一覧で共通）。勝ったほうを太く、負けたほうを薄くする。
// label は左に添える大会名、note はコールドの列を右に取る
function matchRow(m, { label = "", note = false, day = false } = {}) {
  const done = m.status === "completed";
  const side = (n) => {
    const name = m[`team${n}_name`];
    const cls = done && m.winner_id ? (m.winner_id === m[`team${n}_id`] ? " win" : " lose") : "";
    // 連合チームなど長い名前は、小さい字で2行まで
    return `<span class="t t${n}${cls}${name.length > 13 ? " long" : ""}" title="${esc(name)}">${teamHtml(name)}</span>`;
  };
  const score = (n) => `<b class="${m.winner_id && m.winner_id === m[`team${n}_id`] ? "win" : ""}">${m[`team${n}_score`] ?? ""}</b>`;
  const remark = m.called || (day && m.match_date ? fmtDate(m.match_date, { weekday: false }) : "");
  const called = remark ? `<small class="${note ? "mn" : "mc"}">${esc(remark)}</small>` : "";
  return `<button type="button" class="mrow${label ? ` labeled ${segClass("", m.competition_name)}` : ""}${note ? " noted" : ""}" data-year="${m.school_year}" data-cid="${esc(m.competition_id)}" data-id="${esc(m.match_id)}">
    ${label ? `<span class="ml" title="${esc(`${m.competition_name} ${m.round_name}`)}">${esc(label)}</span>` : ""}${side(1)}
    <span><span class="ms num">${done ? `${score(1)}<i>−</i>${score(2)}` : '<i>対</i>'}</span>${note ? "" : called}</span>${side(2)}${note ? called : ""}</button>`;
}

// 続いている同じ大会・同じ回戦の試合を1つにまとめ、見出しに大会名と回戦を1回だけ出す。
// 1試合だけの大会は、見出しを付けずに左に大会名を添えた1行にする
function matchGroups(rows) {
  const groups = [];
  for (const m of rows) {
    const last = groups[groups.length - 1];
    if (last && last.id === m.competition_id && last.round === m.round_name) last.rows.push(m);
    else groups.push({ id: m.competition_id, name: m.competition_name, round: m.round_name, rows: [m] });
  }
  return groups.map((g) => g.rows.length === 1 ? matchRow(g.rows[0], { label: g.round.length <= 5 ? `${g.name} ${g.round}` : g.name }) : `<section class="mgroup ${segClass("", g.name)}"><h4>${esc(g.name)}<small>${esc(g.round)}</small></h4>
    ${g.rows.map((m) => matchRow(m)).join("")}</section>`).join("");
}

function bindMatchRows(root) {
  root.querySelectorAll(".mrow").forEach((row) => row.addEventListener("click", () =>
    openMatch(Number(row.dataset.year), row.dataset.cid, row.dataset.id)));
}

// 直近の大きな結果。夏の地方大会の決勝（代表決定）は1行にまとめ、押すと開く
function recentResults(rows) {
  if (!rows.length) return '<p class="muted note">決勝などの大きな試合が終わると、ここに出ます。</p>';
  const shown = rows.filter((m) => !m.qualifier_final);
  const finals = rows.filter((m) => m.qualifier_final);
  const line = (m) => matchRow(m, { label: `${m.competition_name}${m.round_name === "決勝" ? "" : ` ${m.round_name}`}` });
  return shown.map(line).join("")
    + (finals.length ? `<details class="qualifier-finals"${shown.length ? "" : " open"}><summary>夏の地方大会の決勝（${finals.length}試合）</summary>${finals.map(line).join("")}</details>` : "");
}

const TODAY_COMPETITIONS = 12;

// 開催中の大会。全国大会を先に、次の試合が近い順
function activeCompetitions(rows) {
  if (!rows.length) return '<p class="muted note">開催中の大会はありません。</p>';
  const national = (r) => NATIONAL_NAME.test(r.short_name) ? 0 : 1;
  const sorted = [...rows].sort((a, b) => national(a) - national(b) || (a.next_date || "9").localeCompare(b.next_date || "9"));
  const rest = sorted.length - TODAY_COMPETITIONS;
  return sorted.slice(0, TODAY_COMPETITIONS).map((r) => {
    const now = r.next_date === state.header.date;
    return `<button type="button" class="comp-row ${segClass("", r.short_name)}${national(r) ? "" : " national"}" data-open-year="${r.school_year}" data-open-id="${esc(r.competition_id)}">
      <span title="${esc(r.name)}">${esc(r.short_name)}</span><span class="when${now ? " now" : ""}">${now ? "きょう試合" : r.next_date ? `次は${fmtDate(r.next_date)}` : ""}</span></button>`;
  }).join("") + (rest > 0 ? `<p class="note"><button type="button" class="link" id="t-comps">ほか${rest}大会</button></p>` : "");
}

async function renderToday(content) {
  const data = await call("today");
  if (!data) return;
  renderHeader(data.header);
  const header = data.header;
  const prev = data.previous_day;
  const idle = `<p class="muted note">きょうは試合がありません。</p><p><button type="button" class="btn" id="t-next">次の試合日まで進める</button></p>`;
  content.innerHTML = `<div class="scroll"><div class="today">
      <div>
        ${headlinesPanel(data.headlines)}
        <div class="split">
          <div class="panel"><h3>きょうの注目試合<small class="muted">全国で${header.today_match_count}試合</small></h3>${data.featured.length ? matchGroups(data.featured) : idle}</div>
          <div class="panel"><h3>前の試合日の結果${prev.date ? `<small class="muted">${fmtDate(prev.date)}</small>` : ""}</h3>${prev.matches.length
            ? `${matchGroups(prev.matches)}<p class="note"><button type="button" class="link" id="t-day">この日の試合をすべて見る</button></p>`
            : '<p class="muted note">まだ試合はありません。</p>'}</div>
        </div>
      </div>
      <div>
        <div class="panel"><h3>開催中の大会<small class="muted">${header.active_competitions.length}大会</small></h3>${activeCompetitions(header.active_competitions)}</div>
        <div class="panel"><h3>直近の大きな結果</h3>${recentResults(data.recent_results)}</div>
      </div>
    </div></div>`;
  bindMatchRows(content);
  content.querySelectorAll("[data-open-id]").forEach((row) => row.addEventListener("click", () =>
    openCompetition(Number(row.dataset.openYear), row.dataset.openId)));
  $("t-comps")?.addEventListener("click", () => { state.competitions.view = null; showPage("competitions"); });
  $("t-day")?.addEventListener("click", () => {
    Object.assign(state.matches, { date: prev.date, detail: null, competition: "" });
    showPage("matches");
  });
  $("t-next")?.addEventListener("click", () => advance({ mode: "next_match_day", stop_at_big_scene: false }));
  bindHeadlines(content, data.headlines);
}

// ---- 今日の見出し ----
// 見出しの種類 → 札の色（優勝は金、甲子園の出場は緑、記録は紫、番狂わせ・途切れは赤、ほかは灰）。
// いちばん上の見出しは紙面の1面のように大きく出す
const HEADLINE_TAGS = {
  national_champion: "hl-gold", regional_champion: "hl-gold",
  first_appearance: "hl-green", long_gap: "hl-green", streak: "hl-green", qualified: "hl-green",
  streak_broken: "hl-red", upset: "hl-red", early_exit: "hl-red",
  perfect: "hl-purple", no_hitter: "hl-purple", cycle: "hl-purple",
};

function headlineRow(h, i) {
  const tag = `<span class="hl-tag ${HEADLINE_TAGS[h.kind] || ""}">${esc(h.label)}</span>`;
  if (i) return `<button type="button" class="headline" data-hl="${i}">${tag}<span class="hl-text">${esc(h.text)}</span></button>`;
  // 1面の見出し：本文と、「 ― 」の後ろの大会名を分ける
  const [main, ...rest] = h.text.split(" ― ");
  return `<button type="button" class="headline lead" data-hl="0">${tag}<span class="hl-text">${esc(main)}${rest.length ? `<small>${esc(rest.join(" ― "))}</small>` : ""}</span></button>`;
}

function headlinesPanel(data) {
  if (!data || !data.items.length) return "";
  const rest = data.items.length - data.shown;
  return `<div class="panel front"><div class="hl-date">${fmtDate(data.date)}の出来事</div>
    <div class="headline-list">${data.items.slice(0, data.shown).map(headlineRow).join("")}</div>
    ${rest > 0 ? `<p class="hl-more"><button type="button" class="link" id="hl-more">ほか${rest}件の見出し</button></p>` : ""}</div>`;
}

function bindHeadlines(content, data) {
  if (!data || !data.items.length) return;
  const list = content.querySelector(".headline-list");
  const bind = () => list.querySelectorAll("[data-hl]").forEach((row) => row.addEventListener("click", () => {
    const t = data.items[Number(row.dataset.hl)].target;
    if (t.type === "school") openSchool(t.school_id);
    else openMatch(t.school_year, t.competition_id, t.match_id);
  }));
  bind();
  const more = $("hl-more");
  if (more) more.addEventListener("click", () => {
    list.innerHTML = data.items.map(headlineRow).join("");
    more.remove();
    bind();
  });
}

// 大会の画面（トーナメント表）を開く
function openCompetition(year, competitionId) {
  state.competitions.view = { year, id: competitionId };
  state.page = "competitions";
  renderMenu();
  renderPage();
}

// ---- 都道府県のタイル地図 ----
// 49マスを同じ大きさで日本の形に並べる（並びは config/screen/tile_map_v1.json、地域は秋の地区）。
// 北海道・東京は夏の代表区分（北北海道・南北海道・東東京・西東京）で2マスずつ。マスは
// code（マスのID。分けたマスは区分のコード、ほかは都道府県コード）・prefecture（都道府県コード）・area_id を持つ。
// 地図のデータや画像は使わない。
// opts:
//   tile                 いま選んでいるマス（分けたマスの片方だけを選ぶとき。ランキングの都道府県など）
//   prefecture, region   いま選んでいる都道府県コード・地域（選んだマス・地域は金の色。都道府県で選ぶと2マスとも）
//   pickRegion           地域の名前を押して地域を選べるか
//   prefectures, regions 選べるもの（Set。都道府県コードかマスのID。省くとすべて）。選べないマスは薄くする
//   regionPrefectures    地域ID → 都道府県コードの配列。地域を選んだときに金色にするマス（いまの季節の
//                        地区割り。春の関東には東京が入る）。省くと色分け（秋の地区）のとおり
//   colors               マスのID → 色（勢力図。渡すと地域の色の代わりに塗る）
//   values               マスのID → マスの下に出す小さな文字（数など）
//   legend               左上に地域の代わりに出す HTML（勢力図の凡例）
function tileMapHtml(opts = {}) {
  const map = state.tileMap;
  if (!map) return "";
  const ok = (set, id) => !set || set.has(id);
  const regionOn = (id) => opts.region && opts.region === id;
  const legend = map.regions.map((r) => {
    const can = opts.pickRegion && ok(opts.regions, r.region_id);
    return `<button type="button" class="tile-region ${esc(r.region_id)}${regionOn(r.region_id) ? " on" : ""}"
      ${can ? `data-map-region="${esc(r.region_id)}"` : "disabled"}>${esc(r.name)}</button>`;
  }).join("");
  const tiles = map.tiles.map((t) => {
    const inRegion = opts.region && (opts.regionPrefectures
      ? (opts.regionPrefectures[opts.region] || []).includes(t.prefecture) : t.region_id === opts.region);
    const on = (opts.tile ? opts.tile === t.code : (opts.prefecture && opts.prefecture === t.prefecture)) || inRegion;
    const can = !opts.prefectures || opts.prefectures.has(t.code) || opts.prefectures.has(t.prefecture);
    const paint = (opts.colors || {})[t.code];
    // 色は文字列か {bg, ink}（勢力図の濃い色では文字を白くする）
    const color = paint && typeof paint === "object" ? paint.bg : paint;
    const ink = paint && typeof paint === "object" ? paint.ink : "";
    const value = (opts.values || {})[t.code];
    return `<button type="button" class="tile ${esc(t.region_id)}${t.area_id ? " part" : ""}${on ? " on" : ""}${can ? "" : " off"}"
      style="grid-column:${t.col + 1};grid-row:${t.row + 1}${color && !on ? `;background:${esc(color)}` : ""}${ink && !on ? `;color:${esc(ink)}` : ""}"
      title="${esc(t.full_name)}" ${can ? `data-map-pref="${esc(t.code)}"` : "disabled"}>${esc(t.name)}${value !== undefined ? `<small>${esc(value)}</small>` : ""}</button>`;
  }).join("");
  const picked = opts.tile || opts.prefecture || opts.region ? " picked" : "";
  return `<div class="tile-map${picked}" style="grid-template-columns:repeat(${map.cols},var(--tile));grid-template-rows:repeat(${map.rows},var(--tile))">
    <div class="tile-legend${opts.pickRegion ? " pick" : ""}">${opts.legend !== undefined ? opts.legend : `${opts.pickRegion ? '<span class="muted">地域を選ぶ</span>' : ""}${legend}`}</div>${tiles}</div>`;
}

function mapTile(code) {
  return (state.tileMap ? state.tileMap.tiles : []).find((t) => t.code === code);
}

// 地図を開いて選ばせる。マスを押すと {region: "", prefecture, tile, area}（prefecture は都道府県コード、
// tile は押したマス、area は分けたマスの区分）、地域を押すと {region, prefecture: ""} で終わる
// （同じマス・地域をもう一度押すと解除＝空）。閉じたときは null。
// opts.controls を渡すと、地図の上に季節・区分のボタンを並べる（大会別ベスト8・複数年度の出場校）。
//   controls.filters  いまの絞り込み（segment・level・region・prefecture・competition_id）
//   controls.load(filters) → {filters, options, competitions}（record_filters.cascade_filters の結果）
//   controls.mapOpts(result) → 地図の opts（選べる地域・マスと、選んでいるもの）
//   このときは閉じても選んだ季節・区分を返す（{...filters}）。マスを押すと {...filters, region: "", prefecture, tile, area}
function pickFromMap(opts = {}) {
  const dialog = $("map-dialog");
  $("map-title").textContent = opts.title || "地図から選ぶ";
  const controls = opts.controls;
  let current = opts, draft = controls ? { ...controls.filters } : null;
  return new Promise((resolve) => {
    let done = false;
    const finish = (value) => { if (done) return; done = true; dialog.onclose = null; dialog.close(); resolve(value); };
    dialog.onclose = () => { if (!done) { done = true; resolve(draft); } };
    const draw = () => {
      const bar = controls ? `<div class="map-controls">
        <span class="muted">季節</span><div class="chips">${SEGMENTS.map(([v, label]) => `<button type="button" class="chip${(draft.segment || "") === v ? " on" : ""}" data-map-segment="${esc(v)}">${esc(label)}</button>`).join("")}</div>
        <span class="muted">区分</span><div class="chips">${[["", "すべて"], ...LEVELS.filter(([v]) => v)].map(([v, label]) => {
          const can = !v || current.levels.has(v);
          return `<button type="button" class="chip${(draft.level || "") === v ? " on" : ""}" ${can ? `data-map-level="${esc(v)}"` : "disabled"}>${esc(label)}</button>`;
        }).join("")}</div></div>` : "";
      $("map-body").innerHTML = bar + tileMapHtml(current);
      $("map-body").querySelectorAll("[data-map-pref]").forEach((b) => b.addEventListener("click", () => {
        const t = mapTile(b.dataset.mapPref);
        const same = current.tile ? current.tile === t.code : current.prefecture === t.prefecture && !current.region;
        const picked = same ? { region: "", prefecture: "", tile: "", area: "" }
          : { region: "", prefecture: t.prefecture, tile: t.code, area: t.area_id };
        finish(draft ? { ...draft, ...picked } : picked);
      }));
      $("map-body").querySelectorAll("[data-map-region]").forEach((b) => b.addEventListener("click", () => {
        const id = b.dataset.mapRegion;
        const picked = current.region === id ? { region: "", prefecture: "" } : { region: id, prefecture: "" };
        finish(draft ? { ...draft, ...picked } : picked);
      }));
      const change = (key, value) => async () => {
        const next = await controls.load({ ...draft, [key]: value });
        if (!next || done) return;
        draft = { ...next.filters };
        current = { ...opts, ...controls.mapOpts(next) };
        draw();
      };
      $("map-body").querySelectorAll("[data-map-segment]").forEach((b) => b.addEventListener("click", change("segment", b.dataset.mapSegment)));
      $("map-body").querySelectorAll("[data-map-level]").forEach((b) => b.addEventListener("click", change("level", b.dataset.mapLevel)));
    };
    draw();
    $("map-clear").onclick = () => finish(draft ? { ...draft, region: "", prefecture: "" } : { region: "", prefecture: "" });
    $("map-close").onclick = () => finish(draft);
    dialog.showModal();
  });
}

// ---- 記録 ----

const RECORDS_TABS = [["year", "年度別記録"], ["best8", "大会別ベスト8"], ["entrants", "複数年度の出場校"], ["players", "個人の記録"], ["rankings", "ランキング"]];

function recordsTabs() {
  return `<div class="tabs">${RECORDS_TABS.map(([key, label]) =>
    `<button class="tab ${state.recordsTab === key ? "on" : ""}" data-records-tab="${key}">${label}</button>`).join("")}</div>
    <button class="btn small ghost csv-out" type="button" data-records-csv>CSVに出力</button>
    <button class="btn small ghost ai-out" type="button" data-records-ai title="ゲームの中の全年度の甲子園・神宮・地区大会の上位の記録">AI分析用に出力</button>`;
}

function bindRecordsTabs(content) {
  content.querySelectorAll("[data-records-tab]").forEach((button) => button.addEventListener("click", () => {
    state.recordsTab = button.dataset.recordsTab;
    renderPage();
  }));
  content.querySelectorAll("[data-records-csv]").forEach((button) => button.addEventListener("click", () => exportRecordsCsv(content)));
  content.querySelectorAll("[data-records-ai]").forEach((button) => button.addEventListener("click", () => exportAi("history", {})));
}

// ---- 記録：CSVに出力 ----
// いま見えている表をそのまま文字にして渡し、Python 側（ScreenApi.export_csv）が保存先を聞いて書く。
// 絞り込み・並べ方は画面のまま。地図・札の色は文字だけになる

async function exportRecordsCsv(content) {
  const sections = recordsCsvSections(content);
  if (!sections.length) return showToast("書き出す表がありません", true);
  const tab = (RECORDS_TABS.find(([key]) => key === state.recordsTab) || [])[1] || "";
  const caption = content.querySelector(".record-caption h3")?.textContent.trim()
    || (state.recordsTab === "year" && state.recordsYear ? `${state.recordsYear}年度` : "");
  const name = ["記録", tab, caption, state.header?.date || ""].filter(Boolean).join("_");
  const result = await call("export_csv", name, sections);
  if (result && result.path) showToast(`CSVに出力しました：${result.path}`);
}

// ---- AI分析用に出力 ----
// 保存先のフォルダを選ぶと、その中にフォルダを1つ作り README.md と CSV を書く（phase2_engine/ai_export.py）

async function exportAi(scope, params) {
  const result = await call("export_ai", scope, params);
  if (result && result.path) showToast(`AI分析用に出力しました（${result.files.length}ファイル）：${result.path}`);
}

// 表ごとに { title: 枠の見出し, rows: [[マスの文字, ...], ...] }
function recordsCsvSections(content) {
  // 年度別記録の全国大会の枠は表ではないので、成績の札と学校の並びを行にする
  const nationals = [...content.querySelectorAll(".nationals .panel")].map((panel) => {
    const champ = panel.querySelector(".national-champ");
    const rest = [...panel.querySelectorAll(".national-rest > *")];
    const rows = champ ? [["優勝", csvParts(champ).replace(/^優勝 /, "")]] : [];
    for (let i = 0; i < rest.length; i += 2) rows.push([csvParts(rest[i]), [...rest[i + 1].children].map(csvParts).join(" / ")]);
    return { title: csvParts(panel.querySelector("h3")), rows };
  });
  const tables = [...content.querySelectorAll(".scroll table")].map((table) => {
    const head = table.closest(".panel")?.querySelector("h3") || content.querySelector(".record-caption h3");
    const rows = [...table.rows].map((tr) => [...tr.cells].map(csvCellText));
    return { title: head ? csvParts(head) : "", rows };
  });
  return [...nationals, ...tables].filter((section) => section.rows.length);
}

// 1マスの文字。1マスに複数校（ベスト8の枠・出場校）は「 / 」で区切り、校名・県名・札などは空白で区切る
function csvCellText(cell) {
  const items = cell.querySelectorAll(".b8-slot:not(.empty), .entrant");
  return items.length ? [...items].map(csvParts).join(" / ") : csvParts(cell);
}

function csvParts(el) {
  const parts = [];
  const walker = document.createTreeWalker(el, NodeFilter.SHOW_TEXT);
  for (let node = walker.nextNode(); node; node = walker.nextNode()) {
    const text = node.nodeValue.replace(/[▲▼]/g, "").trim();
    if (text) parts.push(text);
    // 年度別記録のように全角の空白だけで並べた学校は区切る
    else if (node.nodeValue.includes("\u3000") && parts.length) parts.push("/");
  }
  while (parts[parts.length - 1] === "/") parts.pop();
  return parts.join(" ");
}

// 成績の札（優勝は金、準優勝は銀、ベスト4と勝ち残りは緑）
const FINISH_CLASS = { "優勝": "b-top", "準優勝": "b-silver", "ベスト4": "b-mid" };
function finishBadge(finish, label = finish) {
  return finish ? `<span class="badge ${FINISH_CLASS[finish] || (/勝ち残り/.test(finish) ? "active" : "")}">${esc(label)}</span>` : "";
}
// 大会の状態の札（大会の一覧と同じ色）
const RECORD_STATUS_CLASS = { "完了": "completed", "進行中": "active" };
function statusBadge(status) {
  return `<span class="badge ${RECORD_STATUS_CLASS[status] || ""}">${esc(status)}</span>`;
}
// 大会別ベスト8の列。「ベスト8」の列は準々決勝で負けた学校なので見出しは「準々決勝敗退」
const BEST8_COLUMNS = [["優勝", "優勝"], ["準優勝", "準優勝"], ["ベスト4", "ベスト4"], ["ベスト8", "準々決勝敗退"]];

// 「2年連続15回目」「2年ぶり5回目の優勝」の小さな添え書き。初出場・初優勝は金の文字（出場校一覧と同じ）
function countTag(label) {
  return label ? `<small class="count${/初(出場|優勝)$/.test(label) ? " first" : ""}">${esc(label)}</small>` : "";
}

// 選抜の21世紀枠・神宮枠の札（出場校一覧と同じ形）
function basisTag(label) {
  return label ? `<span class="basis inline">${esc(label)}</span>` : "";
}

// 年度の見出し：「2027年度」と回数・状態の札。正式名と日付はマウスを当てたときに出す
function recordYearHead(r, data) {
  const name = r.competition_name || data.competition_name;
  const dates = r.start_date ? `\n${fmtDate(r.start_date, { year: true })}〜${fmtDate(r.end_date, { year: true })}` : "";
  const label = `${r.school_year}年度${r.edition ? ` <small>${esc(r.edition)}</small>` : ""}`;
  const year = r.can_open
    ? `<button class="link" data-record-year="${r.school_year}" data-record-cid="${esc(r.competition_id)}">${label}</button>`
    : label;
  return `<span class="record-year" title="${esc(name + dates)}">${year} ${statusBadge(r.status)}${r.main_confirmed === false && r.status !== "未開催" ? ' <span class="badge">出場校未確定</span>' : ""}</span>`;
}

function entrantsTable(data) {
  const routeName = (route) => data.catalog.find((c) => c.competition_id === route.competition_id)?.name || route.competition_id;
  // 校名と成績の札を1行に。県名は行の見出しにあるので省き、進出元はマウスを当てたときに出す
  const school = (e, withPref) => {
    const routes = e.routes.map(routeName).join("・");
    const pref = withPref ? `<small class="muted">${esc(prefName(data, e.prefecture_code))}</small>` : "";
    const tip = [e.champion_label, routes ? `進出元：${routes}` : ""].filter(Boolean).join("\n");
    return `<span class="entrant"${tip ? ` title="${esc(tip)}"` : ""}><button class="link" data-school="${esc(e.school_id)}">${esc(e.name)}</button>${basisTag(e.basis_label)}${pref}${finishBadge(e.finish)}${countTag(e.count_label)}</span>`;
  };
  if (!data.matrix) {
    return `<table class="list zebra entrants-years"><thead><tr><th>年度</th><th>出場校</th></tr></thead><tbody>${data.rows.map((r) =>
      `<tr><td>${recordYearHead(r, data)}</td><td><details open><summary>${(r.entrants || []).length}校</summary><div class="entrant-list">${(r.entrants || []).map((e) => school(e, false)).join("")}</div></details></td></tr>`).join("")}</tbody></table>`;
  }
  return `<table class="list zebra entrants-matrix"><thead><tr><th>${data.summer ? "代表地区" : "都道府県"}</th>${data.rows.map((r) => `<th>${recordYearHead(r, data)}</th>`).join("")}</tr></thead><tbody>${data.axes.map(([id, label]) => `<tr><td>${esc(label)}</td>${data.rows.map((r) => {
    const entries = (r.entrants || []).filter((e) => e.axis === id);
    return `<td>${entries.map((e) => school(e, id === "unknown")).join("") || `<small class="muted">${r.main_confirmed ? "−" : "未確定"}</small>`}</td>`;
  }).join("")}</tr>`).join("")}</tbody></table>`;
}

function prefName(data, code) {
  return (data.prefectures.find(([c]) => c === code) || [])[1] || "所属不明";
}

// 大会別ベスト8・複数年度の出場校の地図：選べる地域・マスと、選んでいるもの。
// 分かれた地方大会を選んでいるときはそのマスだけ（options.map_area）、ほかは都道府県の2マスとも
function best8MapOpts(o, f) {
  const tile = o.map_area ? (state.tileMap.tiles.find((t) => t.area_id === o.map_area) || {}).code : "";
  return {
    pickRegion: !o.disabled.region, region: f.region, prefecture: f.prefecture, tile: tile || "",
    regions: new Set(o.region.map(([id]) => id)), prefectures: new Set(o.map_prefecture),
    regionPrefectures: o.region_prefectures, levels: new Set(o.level.map(([id]) => id)),
  };
}

// 大会別ベスト8の列ごとの枠の数（優勝1・準優勝1・ベスト4は2・準々決勝敗退は4）。年度が違っても同じ位置に並べる
const BEST8_SLOTS = { "優勝": 1, "準優勝": 1, "ベスト4": 2, "ベスト8": 4 };
const BEST8_YEAR_WIDTH = 16; // 年度の列（%）。残りを枠の数で分ける

function best8Table(data) {
  // 都道府県は全国・地区大会だけ。都道府県の大会・夏の地方大会と、北海道・東京の秋季のように
  // 1つの都道府県だけの地区大会は、みな同じ都道府県なので出さない。県名は「都・府・県」を除く（トーナメント表の札と同じ）
  const prefs = (data.catalog.find((c) => c.competition_id === data.filters.competition_id) || {}).prefectures || [];
  const showPref = data.matrix && prefs.length !== 1;
  const total = Object.values(BEST8_SLOTS).reduce((a, b) => a + b, 0);
  const width = (n) => `${((100 - BEST8_YEAR_WIDTH) * n / total).toFixed(3)}%`;
  // 1行目に校名、2行目に県名・8強以上の回数（折り返さない）、3行目に優勝校の「◯回目の優勝」。
  // 入らなければ文字を小さくし、それでも入らなければ省略して、マウスを当てたら全部出す
  const school = (s) => {
    // 3位決定戦をした大会は、ベスト4の2校に「3位」「4位」
    const notes = [s.place, showPref && s.prefecture ? s.prefecture.replace(/[都府県]$/, "") : "", s.best8_label].filter(Boolean);
    const tip = [s.name, s.basis_label, ...notes, s.champion_label].filter(Boolean).join("\n");
    return `<div class="b8-slot" title="${esc(tip)}"><button class="link b8-name" data-school="${esc(s.school_id)}">${esc(s.name)}</button>
      <small class="b8-notes">${basisTag(s.basis_label)}${notes.map((n) => `<span class="muted">${esc(n)}</span>`).join("")}</small>
      ${s.champion_label ? `<small class="b8-champion">${countTag(s.champion_label)}</small>` : ""}</div>`;
  };
  const cell = (schools, n) => `<div class="b8-slots" style="--slots:${n}">${Array.from({ length: n }, (_, i) =>
    schools[i] ? school(schools[i]) : '<div class="b8-slot empty"></div>').join("")}</div>`;
  // 優勝校の3行目がある年は、その行の枠をみな3行の高さにそろえる
  const third = (r) => BEST8_COLUMNS.some(([finish]) => (r.groups[finish] || []).some((s) => s.champion_label));
  return `<table class="list zebra best8-table"><colgroup><col style="width:${BEST8_YEAR_WIDTH}%">${BEST8_COLUMNS.map(([finish]) => `<col style="width:${width(BEST8_SLOTS[finish])}">`).join("")}</colgroup>
    <thead><tr><th>年度</th>${BEST8_COLUMNS.map(([finish, label]) => `<th>${finishBadge(finish, label)}</th>`).join("")}</tr></thead>
    <tbody>${data.rows.map((r) => `<tr${third(r) ? ' class="b8-third"' : ""}><td>${recordYearHead(r, data)}</td>
      ${BEST8_COLUMNS.map(([finish]) => `<td>${cell(r.groups[finish], BEST8_SLOTS[finish])}</td>`).join("")}</tr>`).join("")}</tbody></table>`;
}

// 枠に入らない校名・2行目・3行目は文字を小さくする（それでも入らなければ「…」で省略。title に全部ある）
function fitBest8Names(root) {
  root.querySelectorAll(".best8-table .b8-name, .best8-table .b8-notes, .best8-table .b8-champion").forEach((el) => {
    el.classList.remove("small");
    if (el.scrollWidth > el.clientWidth) el.classList.add("small");
  });
}

async function renderBest8(content) {
  const entrants = state.recordsTab === "entrants";
  const tab = state.recordsTab;
  const filterStateKey = entrants ? "recordsEntrants" : "recordsBest8";
  const requested = JSON.stringify(state[filterStateKey]);
  const data = await call(entrants ? "records_entrants" : "records_best8", state[filterStateKey]);
  if (requested !== JSON.stringify(state[filterStateKey])) return;
  if (!data || state.page !== "records" || state.recordsTab !== tab) return;
  state[filterStateKey] = data.filters;
  refreshLocation();
  const f = data.filters, o = data.options;
  const select = (key, label, items, disabled = false) => `<label${disabled ? ' class="off"' : ""}>${label}<select id="rb-${key}"${disabled ? " disabled" : ""}>${items.map(([value, text]) =>
    `<option value="${esc(value)}" ${String(f[key] ?? "") === String(value) ? "selected" : ""}>${esc(text)}</option>`).join("")}</select></label>`;
  const years = data.years.map((y) => [y, `${y}年度`]);
  const yearSelect = (id, value) => `<select id="${id}">${(years.some(([y]) => y === value) ? years : [[value, `${value}年度`], ...years])
    .map(([y, text]) => `<option value="${y}" ${y === value ? "selected" : ""}>${text}</option>`).join("")}</select>`;
  const toggle = (key, label) => `<label class="toggle"><input type="checkbox" id="rb-${key}" ${f[key] ? "checked" : ""}>${label}</label>`;
  const hidden = data.hidden_upcoming ? `（未開催${data.hidden_upcoming}年度を隠しています）` : "";
  let table = "";
  if (data.rows.length) table = entrants ? entrantsTable(data) : best8Table(data);
  content.innerHTML = `<div class="head"><h2>記録</h2>${recordsTabs()}</div>
    <div class="filters">
      ${select("segment", "季節", SEGMENTS)}
      ${select("level", "区分", [["", "すべて"], ...o.level])}
      ${select("region", "地域", [["", "すべて"], ...o.region], o.disabled.region)}
      ${select("prefecture", "都道府県", [["", "すべて"], ...o.prefecture], o.disabled.prefecture)}
      <button class="btn small" type="button" id="rb-map">地図から選ぶ</button>
      ${select("competition_id", "大会", data.competitions.map((c) => [c.competition_id, c.name]))}
      <span class="sep"></span>
      ${select("count", "年数", [[5, "5年"], [10, "10年"], [20, "20年"]])}
      <form id="rb-range"><label>年度${yearSelect("rb-start", data.start)}〜${yearSelect("rb-end", data.end)}</label>
        <button class="btn small" type="submit">表示</button><button class="btn small" type="button" id="rb-latest">最新年度</button></form>
      <span class="spacer"></span>
    </div>
    <div class="scroll best8-scroll">
      <div class="record-caption"><h3>${esc(data.competition_name)}</h3>
        <span class="muted">${data.start}〜${data.end}年度${hidden}。校名は大会当時の名前です。${entrants ? "" : "8強以上の回数はゲーム開始後の記録だけを数えています。"}</span>
        <span class="spacer"></span>
        ${entrants && data.matrix ? toggle("only_entered", "出場のあった都道府県だけ") : ""}
        ${toggle("show_upcoming", "未開催の年度も出す")}</div>
      ${data.before_start && data.rows.length ? `<p class="muted before-start">${data.before_start.start === data.before_start.end ? data.before_start.start : `${data.before_start.start}〜${data.before_start.end}`}年度はゲーム開始前のため記録がありません（ゲーム開始は${data.earliest}年度）。</p>` : ""}
      ${table}
      ${data.empty_hint ? `<p class="muted empty-hint">${esc(data.empty_hint)}</p>` : ""}</div>`;
  bindRecordsTabs(content);
  for (const key of ["segment", "level", "region", "prefecture", "competition_id", "count"]) {
    $("rb-" + key).addEventListener("change", (e) => {
      state[filterStateKey][key] = e.target.value;
      // 年数変更は終了年度を維持し、その年数の範囲へ戻す。
      if (key === "count") delete state[filterStateKey].start;
      renderPage();
    });
  }
  // 地図から地域・都道府県を選ぶ（選べるものだけ押せる）。地図の中で季節・区分も選び直せる
  $("rb-map").addEventListener("click", async () => {
    const picked = await pickFromMap({
      title: "地図から選ぶ（季節・区分・地域・都道府県）",
      ...best8MapOpts(o, f),
      controls: {
        filters: { segment: f.segment, level: f.level, region: f.region, prefecture: f.prefecture, competition_id: f.competition_id },
        load: (filters) => call("records_filter_options", filters),
        mapOpts: (result) => best8MapOpts(result.options, result.filters),
      },
    });
    if (!picked) return;
    // マスを押したときは、2つに分かれる大会（夏の北北海道など）ならそのマスの大会を選ぶ（record_filters.map_pick）
    const { tile, area, ...filters } = picked;
    if (tile !== undefined) Object.assign(filters, { map_pick: { prefecture: filters.prefecture, area } });
    Object.assign(state[filterStateKey], filters);
    renderPage();
  });
  for (const key of ["only_entered", "show_upcoming"]) {
    const box = $("rb-" + key);
    if (box) box.addEventListener("change", (e) => { state[filterStateKey][key] = e.target.checked; renderPage(); });
  }
  $("rb-range").addEventListener("submit", (e) => {
    e.preventDefault();
    const start = $("rb-start").value, end = $("rb-end").value;
    if (Number(start) > Number(end)) return showToast("開始年度・終了年度を確認してください", true);
    Object.assign(state[filterStateKey], { start, end });
    renderPage();
  });
  $("rb-latest").addEventListener("click", () => {
    delete state[filterStateKey].start; delete state[filterStateKey].end;
    renderPage();
  });
  if (!entrants) fitBest8Names(content);
  content.querySelectorAll("[data-school]").forEach((a) => a.addEventListener("click", () => openSchool(a.dataset.school)));
  content.querySelectorAll("[data-record-cid]").forEach((a) => a.addEventListener("click", () => openCompetition(Number(a.dataset.recordYear), a.dataset.recordCid)));
}

// ---- 記録：個人の記録 ----

// 順位の札：1位は金、2位は銀、3位は緑（成績の札と同じ決まり）
const RANK_CLASS = { 1: "b-top", 2: "b-silver", 3: "b-mid" };
// 達成の記録の札：完全試合は金、ノーヒットノーランは銀、サイクル安打は緑
const FEAT_CLASS = { perfect: "b-top", no_hitter: "b-silver", cycle: "b-mid" };

function recordPerson(r) {
  return playerLink(r.school_id, r.player_id, r.name, r.player_year);
}

function recordSchool(r) {
  return `<span class="link" data-school="${esc(r.school_id)}">${esc(r.school_name)}</span><small class="muted">${esc(r.prefecture)}</small>`;
}

function leaderTable(c) {
  const rows = c.rows.map((r) => `<tr><td class="n">${r.rank <= 3 ? `<span class="badge ${RANK_CLASS[r.rank]}">${r.rank}</span>` : r.rank}</td>
    <td>${recordPerson(r)}</td><td>${recordSchool(r)}</td><td class="n">${r.grade ? `${r.grade}年` : ""}</td>
    <td class="n strong">${esc(r.value)}</td><td class="muted">${esc(r.note)}${r.rest ? `<small class="rest">ほか同率${r.rest}人</small>` : ""}</td></tr>`).join("");
  return `<div class="panel leader"><h3>${esc(c.label)}${c.qualified ? '<small class="muted">（規定以上）</small>' : ""}</h3>
    ${rows ? `<table class="list zebra leaders"><thead><tr><th>順位</th><th>選手</th><th>学校</th><th>学年</th><th>${esc(c.label)}</th><th></th></tr></thead><tbody>${rows}</tbody></table>`
      : '<p class="muted">該当する選手はいません</p>'}</div>`;
}

function featTables(data) {
  const yearCell = (r) => `${r.school_year}年度`;
  const matchCell = (r) => r.match_id ? `<span class="link" data-match="${esc(r.match_id)}" data-match-year="${r.season_year}" data-match-cid="${esc(r.competition_id)}">${fmtDate(r.match_date)}</span>${r.opponent_name ? `<small class="muted">対${esc(r.opponent_name)}</small>` : ""}` : "";
  const featRows = (rows) => rows.map((r) => `<tr><td>${yearCell(r)}</td><td>${esc(r.competition_name)}</td>
    <td><span class="badge ${FEAT_CLASS[r.kind]}">${esc(r.label)}</span></td><td>${recordPerson(r)}</td><td>${recordSchool(r)}</td>
    <td>${matchCell(r)}</td><td class="muted">${esc(r.detail)}</td></tr>`).join("");
  const best = (rows, unit) => rows.map((r) => `<tr><td>${yearCell(r)}</td><td>${esc(r.competition_name)}</td><td class="n strong">${r.value}${unit}</td>
    <td class="holders">${r.holders.map((h) => `<span class="entrant">${recordPerson(h)}${recordSchool(h)}${matchCell({ ...h, competition_id: r.competition_id })}</span>`).join("")}${r.rest ? `<small class="muted">ほか${r.rest}人</small>` : ""}</td></tr>`).join("");
  const table = (head, body, empty) => body
    ? `<table class="list zebra feats"><thead><tr>${head.map((h) => `<th>${h}</th>`).join("")}</tr></thead><tbody>${body}</tbody></table>`
    : `<p class="muted">${empty}</p>`;
  const head = ["年度", "大会", "記録", "選手", "学校", "試合", "内容"];
  const reference = data.feats.filter((r) => r.reference);
  return `<div class="panel"><h3>ノーヒットノーラン・完全試合・サイクル安打</h3>
      ${table(head, featRows(data.feats.filter((r) => !r.reference)), "まだ達成した選手はいません")}</div>
    ${reference.length ? `<div class="panel"><details class="feat-references"><summary><b>参考記録：コールドの試合のノーヒットノーラン・完全試合（${reference.length}件）</b></summary>
      ${table(head, featRows(reference), "")}</details></div>` : ""}
    <div class="panel"><h3>1試合の最多奪三振（大会ごと）</h3>${table(["年度", "大会", "奪三振", "選手"], best(data.strikeouts, ""), "記録がありません")}</div>
    <div class="panel"><h3>1大会の最多本塁打（大会ごと）</h3>${table(["年度", "大会", "本塁打", "選手"], best(data.home_runs, "本"), "記録がありません")}</div>`;
}

async function renderPlayerRecords(content) {
  const requested = JSON.stringify(state.recordsPlayers);
  const data = await call("records_players", state.recordsPlayers);
  if (requested !== JSON.stringify(state.recordsPlayers)) return;
  if (!data || state.page !== "records" || state.recordsTab !== "players") return;
  const view = state.recordsPlayers.view === "feats" ? "feats" : "leaders";
  state.recordsPlayers = { ...data.filters, view };
  refreshLocation();
  const f = data.filters;
  const opt = (value, text, on) => `<option value="${esc(value)}" ${String(on ?? "") === String(value) ? "selected" : ""}>${esc(text)}</option>`;
  const levelName = { national: "全国", regional: "地区", local: "都道府県" };
  const groups = ["national", "regional", "local"].map((level) => {
    const items = data.competitions.filter((c) => c.level === level);
    return items.length ? `<optgroup label="${levelName[level]}">${items.map((c) => opt(c.competition_id, c.name, f.competition_id)).join("")}</optgroup>` : "";
  }).join("");
  const rule = data.rule;
  const batting = data.categories.filter((c) => c.kind === "batting").map(leaderTable).join("");
  const pitching = data.categories.filter((c) => c.kind === "pitching").map(leaderTable).join("");
  content.innerHTML = `<div class="head"><h2>記録</h2>${recordsTabs()}</div>
    <div class="filters">
      <label>年度<select id="rp-year">${data.years.map(([y, text]) => opt(y, text, f.year)).join("")}</select></label>
      <label>大会<select id="rp-competition_id">${opt("", f.year === "all" ? "公式戦すべて" : "その年度の公式戦すべて", f.competition_id)}${groups}</select></label>
      <label>地域<select id="rp-region">${opt("", "すべて", f.region)}${data.regions.map(([id, name]) => opt(id, name, f.region)).join("")}</select></label>
      <label>都道府県<select id="rp-prefecture">${opt("", "すべて", f.prefecture)}${data.prefectures.map(([code, name]) => opt(code, name, f.prefecture)).join("")}</select></label>
      <button class="btn small" type="button" id="rp-map">地図から選ぶ</button>
      <label>学年<select id="rp-grade">${[["", "すべて"], [1, "1年"], [2, "2年"], [3, "3年"]].map(([g, text]) => opt(g, text, f.grade)).join("")}</select></label>
      <span class="sep"></span>
      <div class="chips"><button class="chip ${view === "leaders" ? "on" : ""}" data-rp-view="leaders">部門の上位</button>
      <button class="chip ${view === "feats" ? "on" : ""}" data-rp-view="feats">達成の記録</button></div>
    </div>
    <div class="scroll">
      ${view === "leaders" ? `<p class="muted record-note">各部門${rule.leaders}位まで。打率は${rule.minimum.plate_appearances}打席以上でチームの試合数×${rule.plate_appearances}打席以上、防御率は${rule.minimum.innings}回以上でチームの試合数×${rule.innings}回以上の選手だけです。${f.grade ? "学年は、その学年だった年度の記録です。" : ""}</p>
        <h3 class="record-group">打撃</h3><div class="leaders-grid">${batting}</div>
        <h3 class="record-group">投手</h3><div class="leaders-grid">${pitching}</div>
        ${data.undecided ? `<p class="muted record-note">勝利投手を決められなかった試合が${data.undecided}試合あります（勝利に数えていません）。</p>` : ""}`
      : featTables(data)}
    </div>`;
  bindRecordsTabs(content);
  for (const key of ["year", "competition_id", "region", "prefecture", "grade"]) {
    $("rp-" + key).addEventListener("change", (e) => {
      state.recordsPlayers[key] = e.target.value;
      if (key === "region") state.recordsPlayers.prefecture = "";
      renderPage();
    });
  }
  $("rp-map").addEventListener("click", async () => {
    const picked = await pickFromMap({
      title: "地図から選ぶ（地域・都道府県）", pickRegion: true, region: f.region, prefecture: f.prefecture,
    });
    if (!picked) return;
    Object.assign(state.recordsPlayers, { region: picked.region, prefecture: picked.prefecture });
    renderPage();
  });
  content.querySelectorAll("[data-rp-view]").forEach((b) => b.addEventListener("click", () => {
    state.recordsPlayers.view = b.dataset.rpView;
    renderPage();
  }));
  content.querySelectorAll(".link[data-school]").forEach((a) => a.addEventListener("click", () => openSchool(a.dataset.school)));
  content.querySelectorAll(".link[data-match]").forEach((a) => a.addEventListener("click", () =>
    openMatch(Number(a.dataset.matchYear), a.dataset.matchCid, a.dataset.match)));
  bindPlayerLinks(content);
}

// ---- 記録：ランキング ----

// 勢力図の色：1系統（緑）の濃さ5段階。薄い段は黒い文字、濃い段は白い文字。値のない県は地の色
const RANK_COLORS = [
  { bg: "#dcebdf", ink: "#10181a" }, { bg: "#a8d2b6", ink: "#10181a" }, { bg: "#66ae87", ink: "#10181a" },
  { bg: "#2a7f57", ink: "#ffffff" }, { bg: "#0f4a32", ink: "#ffffff" },
];
const RANK_EMPTY = { bg: "var(--line2)", ink: "var(--faint)" };
const RANK_KINDS = [["koshien", "夏＋選抜"], ["summer", "夏の甲子園"], ["spring", "選抜"]];
const RANK_METRICS = [["appearances", "出場"], ["wins", "勝利"], ["rate", "勝率"], ["championships", "優勝"]];
// 学校別の列：[キー, 見出し, 小さな添え書き]。キーは「種類.項目」か大会の優勝（ゲームだけ）
const RANK_SCHOOL_COLUMNS = [
  ["K.appearances", "出場"], ["K.wins", "勝"], ["K.losses", "敗"], ["K.rate", "勝率"], ["K.championships", "優勝"],
  ["jingu", "神宮優勝", "ゲームで"], ["regional", "地区優勝", "ゲームで"], ["prefectural", "県大会優勝", "ゲームで"],
];

// 北海道・東京を2つに分けるのは夏の代表区分による（名前の上の注）
const SPLIT_NOTE = "北海道・東京は夏の甲子園の代表区分（北北海道・南北海道・東東京・西東京）で分けています。";

// 勢力図の欄の甲子園の種類・地図の色のボタン（上の絞り込みと同じ値を動かす）
function rankChips(key, items, value) {
  return `<div class="chips">${items.map(([v, label]) => `<button type="button" class="chip${v === value ? " on" : ""}" data-rk-${key}="${esc(v)}">${esc(label)}</button>`).join("")}</div>`;
}

function rankRate(v) {
  return v == null ? "−" : (v >= 1 ? "1.000" : v.toFixed(3).replace(/^0/, ""));
}

function rankValue(row, key, kind) {
  if (key === "name") return row.name;
  if (key === "prefecture") return row.order ?? row.prefecture_code;
  const [part, field] = key.split(".");
  return field ? row[part === "K" ? kind : part][field] : row[part];
}

// 並べた行に順位（同じ値は同じ順位）を付ける。校名・都道府県の順に並べたときは順位を出さない
function rankedRows(rows, sort, kind) {
  const dir = sort.dir || -1;
  const keyOf = (r) => rankValue(r, sort.key, kind);
  const sorted = [...rows].sort((a, b) => {
    const x = keyOf(a), y = keyOf(b);
    // 同じ値なら甲子園の出場の多い順、次に都道府県・校名の順
    if (x === y) return (b[kind].appearances - a[kind].appearances)
      || ((a.order ?? 0) - (b.order ?? 0)) || (a.prefecture_code || "").localeCompare(b.prefecture_code || "") || (a.name || "").localeCompare(b.name || "");
    if (x == null) return 1;
    if (y == null) return -1;
    return (x < y ? -1 : 1) * dir;
  });
  if (["name", "prefecture"].includes(sort.key)) return sorted.map((r) => ({ ...r, rank: "" }));
  let rank = 0, last;
  return sorted.map((r, i) => {
    const v = keyOf(r);
    if (i === 0 || v !== last) { rank = i + 1; last = v; }
    return { ...r, rank };
  });
}

function rankHead(key, label, sort, note = "") {
  const on = sort.key === key;
  const text = ["name", "prefecture"].includes(key);
  return `<th class="sortable${text ? "" : " n"}${on ? " sorted" : ""}" data-rank-sort="${esc(key)}">${esc(label)}${note ? `<small>${esc(note)}</small>` : ""}${on ? (sort.dir > 0 ? " ▲" : " ▼") : ""}</th>`;
}

function rankMapLegend(map, metric) {
  const fmt = (v) => metric === "rate" ? rankRate(v) : String(v);
  const label = RANK_METRICS.find(([k]) => k === metric)[1];
  if (!map.bounds.length) return `<span class="muted">${esc(label)}：まだ記録がありません</span>`;
  return `<span class="muted">${esc(label)}</span>${map.bounds.map(([lo, hi], i) =>
    `<span class="rank-key"><i style="background:${RANK_COLORS[i].bg}"></i>${map.integer ? (lo === hi ? lo : `${lo}〜${hi}`) : `${fmt(lo)}〜${fmt(hi)}`}</span>`).join("")}
    <span class="rank-key"><i style="background:${RANK_EMPTY.bg}"></i>${metric === "rate" ? "試合なし・0" : "0"}</span>`;
}

// ---- ランキング：都道府県別の対戦成績（甲子園。ゲーム開始後の試合だけ） ----

function wl(w, l) {
  return `<span class="num">${w}勝${l}敗</span>`;
}

function matchupOpponent(o) {
  return o ? `<span class="link" data-mu-area="${esc(o.area)}">${esc(o.name)}</span> <span class="muted num">${o.wins}-${o.losses}</span>` : '<span class="muted">−</span>';
}

function matchupBody(mu) {
  const sel = mu.selected;
  // 地図：選んでいなければ勝率の濃さ、選んでいれば相手ごとの勝ち越し（緑）・負け越し（赤）
  // 試合のない地域は灰色（地方の色のままだと成績のように見える）
  const colors = Object.fromEntries(mu.rows.map((r) => [r.area, RANK_EMPTY])), values = {};
  if (sel) {
    for (const o of sel.opponents) {
      if (o.same) continue;
      colors[o.area] = o.wins > o.losses ? { bg: "#6fbf73", ink: "#10161d" } : o.wins < o.losses ? { bg: "#d9676c", ink: "#10161d" } : { bg: "#c9b26b", ink: "#10161d" };
      values[o.area] = `${o.wins}-${o.losses}`;
    }
  } else {
    const rates = mu.rows.filter((r) => r.rate != null).map((r) => r.rate);
    const low = Math.min(...rates), top = Math.max(...rates);
    for (const r of mu.rows) {
      if (r.rate == null) continue;
      const step = top > low ? Math.min(4, Math.floor((r.rate - low) / (top - low) * 5)) : 2;
      colors[r.area] = RANK_COLORS[step];
      values[r.area] = `${r.wins}-${r.losses}`;
    }
  }
  const map = `<div class="panel rank-map"><h3>${sel ? `${esc(sel.name)}から見た相手の地域` : "地域ごとの勝敗（色は勝率）"}</h3>
    ${tileMapHtml({ colors, values, tile: sel ? sel.area : "", legend: "" })}
    <p class="muted record-note">${sel ? "緑は勝ち越し、赤は負け越し、黄は五分。もう一度押すと選択を外します。" : "マスを押すと、その地域の対戦成績を出します。"}</p></div>`;
  if (!sel) {
    return `<div class="rank-split"><table class="list zebra rankings matchups"><thead><tr><th>地域</th><th class="n">勝</th><th class="n">敗</th><th class="n">勝率</th>
      <th>いちばん勝ち越している相手</th><th>いちばん負け越している相手</th></tr></thead>
      <tbody>${mu.rows.map((r) => `<tr><td><span class="link" data-mu-area="${esc(r.area)}">${esc(r.name)}</span></td>
        <td class="n">${r.wins}</td><td class="n">${r.losses}</td><td class="n">${rankRate(r.rate)}</td>
        <td>${matchupOpponent(r.best)}</td><td>${matchupOpponent(r.worst)}</td></tr>`).join("")}</tbody></table>${map}</div>`;
  }
  const opponents = sel.opponents.map((o) => `<tr><td>${o.same ? `${esc(o.name)} <span class="badge">同じ地域どうし</span>` : `<span class="link" data-mu-area="${esc(o.area)}">${esc(o.name)}</span>`}</td>
    <td class="n">${o.wins}</td><td class="n">${o.losses}</td><td class="n">${rankRate(o.rate)}</td></tr>`).join("");
  const games = sel.games.map((g) => `<tr class="click" data-year="${g.school_year}" data-cid="${esc(g.competition_id)}" data-mu-match="${esc(g.match_id)}">
    <td class="num nowrap">${g.school_year}</td><td class="nowrap">${esc(g.competition_name)}</td><td class="nowrap">${esc(g.round_name)}</td>
    <td class="${g.won ? "w" : ""}">${esc(g.school_name)}</td><td class="n">${g.score ?? ""}−${g.opponent_score ?? ""}</td>
    <td class="${g.won ? "" : "w"}">${esc(g.opponent_name)}<small class="muted">（${esc(g.opponent_area)}${g.same_area ? "・同じ地域" : ""}）</small></td></tr>`).join("");
  return `<div class="rank-split"><div>
      <div class="panel"><h3>${esc(sel.name)}の対戦成績　${wl(sel.wins, sel.losses)}　<span class="muted">勝率 ${rankRate(sel.rate)}</span>
        <button class="btn small" id="mu-clear" style="margin-left:12px">選択を外す</button></h3>
        ${opponents ? `<table class="list zebra rankings matchups"><thead><tr><th>相手の地域</th><th class="n">勝</th><th class="n">敗</th><th class="n">勝率</th></tr></thead><tbody>${opponents}</tbody></table>`
          : '<p class="muted">この条件では試合がありません。</p>'}</div>
      ${games ? `<div class="panel"><h3>試合（${sel.games.length}）<small class="muted">　押すと試合の画面へ</small></h3>
        <table class="list zebra matchup-games"><thead><tr><th class="nowrap">年度</th><th>大会</th><th>回戦</th><th>学校</th><th class="n">スコア</th><th>相手</th></tr></thead><tbody>${games}</tbody></table></div>` : ""}
    </div>${map}</div>`;
}

async function renderRankings(content) {
  const requested = JSON.stringify(state.recordsRankings);
  const sort = state.recordsRankings.sort || { key: "K.appearances", dir: -1 };
  // 学校別に出す学校は並べ替えの項目で決まる（サーバー側で絞る）
  const data = await call("records_rankings", { ...state.recordsRankings, sort_key: sort.key });
  if (requested !== JSON.stringify(state.recordsRankings)) return;
  if (!data || state.page !== "records" || state.recordsTab !== "rankings") return;
  const { sort_key: _sortKey, ...filters } = data.filters;
  state.recordsRankings = { ...filters, sort };
  refreshLocation();
  const f = data.filters, kind = f.kind;
  const opt = (value, text, on) => `<option value="${esc(value)}" ${String(on ?? "") === String(value) ? "selected" : ""}>${esc(text)}</option>`;
  const select = (key, label, items, extra = "") => `<label>${label}<select id="rk-${key}" ${extra}>${items.map(([v, t]) => opt(v, t, f[key])).join("")}</select></label>`;
  const schoolsView = f.view === "schools";
  const matchupView = !schoolsView && f.pref_view === "matchups";
  const sourceNote = matchupView ? "ゲーム開始後の甲子園の試合だけを数えています（実際の記録には1試合ずつの結果がないため）。"
    : data.use_actual
    ? "甲子園は実際の記録（ゲーム開始前）とゲームの記録の合計です。神宮・地区・県大会の優勝はゲームの記録だけです。"
    : (f.period === "game" ? "ゲーム開始後の記録だけを数えています。"
      : "直近の期間は、ゲームの記録だけを数えます（実際の記録には年ごとの勝敗がないため）。");
  const period = data.years.length ? `ゲームの記録：${data.years[0]}〜${data.years[1]}年度。` : "";
  let body;
  if (matchupView) {
    body = matchupBody(data.matchups);
  } else if (schoolsView) {
    const rows = rankedRows(data.schools, sort, kind);
    body = `<table class="list zebra rankings"><thead><tr><th class="n">順位</th>${rankHead("name", "学校", sort)}${rankHead("prefecture", "都道府県", sort)}<th>設置者</th>
      ${RANK_SCHOOL_COLUMNS.map(([k, label, note]) => rankHead(k, label, sort, note)).join("")}</tr></thead>
      <tbody>${rows.map((r) => `<tr><td class="n">${r.rank}</td><td><span class="link" data-school="${esc(r.school_id)}">${esc(r.name)}</span></td>
        <td>${esc(r.prefecture)}</td><td class="muted">${esc(r.ownership)}</td>
        ${RANK_SCHOOL_COLUMNS.map(([k]) => {
          const v = rankValue(r, k, kind);
          return `<td class="n${sort.key === k ? " strong" : ""}">${k.endsWith(".rate") ? rankRate(v) : (v || '<span class="muted">0</span>')}</td>`;
        }).join("")}</tr>`).join("")}</tbody></table>
      ${rows.length ? "" : '<p class="muted empty-hint">条件に合う学校がありません。</p>'}`;
  } else {
    const rows = rankedRows(data.prefecture_rows, sort.key.startsWith("K.") || sort.key === "prefecture" ? sort : { key: "K.appearances", dir: -1 }, kind);
    const colors = Object.fromEntries(Object.entries(data.map.classes).map(([code, c]) => [code, c == null ? RANK_EMPTY : RANK_COLORS[c]]));
    const values = Object.fromEntries(Object.entries(data.map.values).map(([code, v]) => [code, f.metric === "rate" ? rankRate(v) : v]));
    body = `<div class="rank-split">
      <table class="list zebra rankings"><thead><tr><th class="n">順位</th>${rankHead("prefecture", "都道府県", sort)}
        ${RANK_SCHOOL_COLUMNS.slice(0, 5).map(([k, label]) => rankHead(k, label, sort)).join("")}</tr></thead>
        <tbody>${rows.map((r) => `<tr><td class="n">${r.rank}</td><td><span class="link" data-rank-pref="${esc(r.prefecture_code)}">${esc(r.prefecture)}</span></td>
          ${RANK_SCHOOL_COLUMNS.slice(0, 5).map(([k]) => {
            const v = rankValue(r, k, kind);
            return `<td class="n">${k.endsWith(".rate") ? rankRate(v) : v}</td>`;
          }).join("")}</tr>`).join("")}</tbody></table>
      <div class="panel rank-map"><h3>勢力図（${esc(RANK_KINDS.find(([k]) => k === kind)[1])}の${esc(RANK_METRICS.find(([k]) => k === f.metric)[1])}）</h3>
        <div class="map-controls">${rankChips("kind", RANK_KINDS, kind)}${rankChips("metric", RANK_METRICS, f.metric)}</div>
        ${tileMapHtml({ colors, values, legend: rankMapLegend(data.map, f.metric) })}
        <p class="muted record-note">マスを押すと、その都道府県の学校別に移ります。${SPLIT_NOTE}</p></div></div>`;
  }
  content.innerHTML = `<div class="head"><h2>記録</h2>${recordsTabs()}</div>
    <div class="filters">
      <div class="chips"><button class="chip ${schoolsView ? "on" : ""}" data-rk-view="schools">学校別</button>
      <button class="chip ${schoolsView ? "" : "on"}" data-rk-view="prefectures">都道府県別</button></div>
      ${schoolsView ? "" : `<div class="chips"><button class="chip ${matchupView ? "" : "on"}" data-rk-pview="totals">通算</button>
        <button class="chip ${matchupView ? "on" : ""}" data-rk-pview="matchups">対戦成績</button></div>`}
      <span class="sep"></span>
      ${select("kind", "甲子園", RANK_KINDS)}
      ${select("period", "期間", data.periods)}
      ${schoolsView ? `<span class="sep"></span>
        ${select("region", "地域", [["", "すべて"], ...data.regions])}
        ${select("prefecture", "都道府県", [["", "すべて"], ...data.prefectures])}
        <button class="btn small" type="button" id="rk-map">地図から選ぶ</button>
        ${select("owner", "設置者", [["", "すべて"], ["private", "私立"], ["public", "公立"]])}`
        : (matchupView ? "" : `${select("metric", "地図の色", RANK_METRICS)}`)}
    </div>
    <div class="scroll">
      <p class="muted record-note">${esc(period + sourceNote)}${schoolsView ? esc(data.basis_note) : ""}${!schoolsView || (mapTile(f.prefecture) || {}).area_id ? SPLIT_NOTE : ""}${matchupView ? "地域を押すと、相手の地域ごとの成績と試合を出します。" : "見出しを押すと並べ替えます。"}</p>
      ${body}
    </div>`;
  bindRecordsTabs(content);
  for (const key of ["kind", "period", "region", "prefecture", "owner", "metric"]) {
    const el = $("rk-" + key);
    if (el) el.addEventListener("change", (e) => {
      state.recordsRankings[key] = e.target.value;
      if (key === "region") state.recordsRankings.prefecture = "";
      renderPage();
    });
  }
  for (const key of ["kind", "metric"]) {
    content.querySelectorAll(`[data-rk-${key}]`).forEach((b) => b.addEventListener("click", () => {
      state.recordsRankings[key] = b.dataset[key === "kind" ? "rkKind" : "rkMetric"];
      renderPage();
    }));
  }
  content.querySelectorAll("[data-rk-view]").forEach((b) => b.addEventListener("click", () => {
    state.recordsRankings.view = b.dataset.rkView;
    renderPage();
  }));
  content.querySelectorAll("[data-rk-pview]").forEach((b) => b.addEventListener("click", () => {
    state.recordsRankings.pref_view = b.dataset.rkPview;
    renderPage();
  }));
  if (matchupView) {
    // 地域を選ぶ（表の行・地図のマス。同じ地域をもう一度押すと外す）
    const pick = (code) => {
      state.recordsRankings.area = state.recordsRankings.area === code ? "" : code;
      renderPage();
    };
    content.querySelectorAll("[data-mu-area]").forEach((a) => a.addEventListener("click", () => pick(a.dataset.muArea)));
    content.querySelectorAll(".rank-map [data-map-pref]").forEach((b) => b.addEventListener("click", () => pick(b.dataset.mapPref)));
    const clear = $("mu-clear");
    if (clear) clear.addEventListener("click", () => pick(""));
    content.querySelectorAll("tr[data-mu-match]").forEach((tr) => tr.addEventListener("click", () =>
      openMatch(Number(tr.dataset.year), tr.dataset.cid, tr.dataset.muMatch)));
    return;
  }
  content.querySelectorAll("[data-rank-sort]").forEach((th) => th.addEventListener("click", () => {
    const key = th.dataset.rankSort;
    // 数は多い順から、校名・都道府県は並びの順から
    const first = ["name", "prefecture"].includes(key) ? 1 : -1;
    state.recordsRankings.sort = { key, dir: sort.key === key ? -sort.dir : first };
    renderPage();
  }));
  const toPrefecture = (code) => {
    Object.assign(state.recordsRankings, { view: "schools", prefecture: code, region: "" });
    renderPage();
  };
  content.querySelectorAll("[data-rank-pref]").forEach((a) => a.addEventListener("click", () => toPrefecture(a.dataset.rankPref)));
  content.querySelectorAll(".rank-map [data-map-pref]").forEach((b) => b.addEventListener("click", () => toPrefecture(b.dataset.mapPref)));
  content.querySelectorAll(".link[data-school]").forEach((a) => a.addEventListener("click", () => openSchool(a.dataset.school)));
  const map = $("rk-map");
  if (map) map.addEventListener("click", async () => {
    // 都道府県は地図のマス（北北海道などは夏の代表区分の学校）
    const picked = await pickFromMap({ title: "地図から選ぶ（地域・都道府県）", pickRegion: true, region: f.region, tile: f.prefecture });
    if (!picked) return;
    Object.assign(state.recordsRankings, { region: picked.region, prefecture: picked.tile || "" });
    renderPage();
  });
}

// ---- 能力ランキング（今日の部員の能力。保存はしない） ----

const AR_TEAM_VIEWS = [["overall", "総合"], ["gap", "評判と実力"], ["strength", "都道府県の強さ"], ["competition", "大会の出場校"]];
const AR_PLAYER_VIEWS = [["overall", "総合"], ["position", "守備位置ごと"], ["featured", "プロ注目"]];
const AR_GRADES = [[0, "全学年"], [1, "1年"], [2, "2年"], [3, "3年"]];
const AR_SORTS = [["overall", "総合"], ["batting", "打撃"], ["pitching", "投手"], ["defense", "守備"], ["running", "走力"]];

function reputationRank(rank) {
  return rank ? `<span class="rank r-${esc(rank)}">${esc(rank)}</span>` : '<span class="muted">−</span>';
}

function arAbility(value, strong) {
  return `<td class="n${strong ? " strong" : ""}">${rankHtml(value)} <span class="muted">${value.toFixed(1)}</span></td>`;
}

function arMore(shown, total, unit = "校") {
  return total > shown ? `<p><button class="btn small ar-more" type="button">もっと見る（${shown.toLocaleString()} / ${total.toLocaleString()}${unit}）</button></p>` : "";
}

// 総合・大会の出場校の表。県で絞ったときは「順位」が県内の順位になり、全国の順位を並べる
function arTeamTable(data, rows, inPrefecture) {
  const f = data.filters;
  const head = AR_SORTS.map(([k, label]) => `<th class="sortable n${f.sort_key === k ? " sorted" : ""}" data-ar-sort="${k}">${label}${f.sort_key === k ? " ▼" : ""}</th>`).join("");
  return `<table class="list zebra rankings"><thead><tr><th class="n">${inPrefecture ? "県内の順位" : "順位"}</th>${inPrefecture ? '<th class="n">全国の順位</th>' : ""}
    <th>学校</th><th>都道府県</th><th>評判</th>${head}</tr></thead>
    <tbody>${rows.map((r) => `<tr><td class="n">${r.place}</td>${inPrefecture ? `<td class="n muted">${r.national_place}</td>` : ""}
      <td><span class="link" data-school="${esc(r.school_id)}">${esc(r.name)}</span></td><td>${esc(r.prefecture)}</td>
      <td>${reputationRank(r.reputation)}</td>${AR_SORTS.map(([k]) => arAbility(r.abilities[k], f.sort_key === k)).join("")}</tr>`).join("")}</tbody></table>`;
}

function arGapTable(title, part, note) {
  return `<div class="panel"><h3>${esc(title)}</h3><p class="muted record-note">${esc(note)}</p>
    ${part.rows.length ? `<table class="list zebra rankings"><thead><tr><th>学校</th><th>都道府県</th><th>評判</th><th class="n">評判の順位</th><th class="n">総合</th><th class="n">総合の順位</th><th class="n">差</th></tr></thead>
    <tbody>${part.rows.map((r) => `<tr><td><span class="link" data-school="${esc(r.school_id)}">${esc(r.name)}</span></td><td>${esc(r.prefecture)}</td>
      <td>${reputationRank(r.reputation)}</td><td class="n">${r.reputation_place}</td><td class="n">${rankHtml(r.overall)} <span class="muted">${r.overall.toFixed(1)}</span></td>
      <td class="n">${r.overall_place}</td><td class="n strong">${r.gap}</td></tr>`).join("")}</tbody></table>` : '<p class="muted empty-hint">当てはまる学校はありません。</p>'}
    ${arMore(part.rows.length, part.total)}</div>`;
}

// 選手の能力の1マス（文字と値。球速は km/h）
function arPlayerValue(item) {
  if (!item || item.value == null) return '<span class="muted">−</span>';
  return item.rank ? `<span class="rank r-${item.rank}">${item.rank}</span> <span class="muted">${item.value}</span>`
    : `${item.value}<span class="muted">km/h</span>`;
}

function arPlayers(data) {
  const f = data.filters, view = f.player_view;
  if (!data.has_players) return '<div class="empty">部員のデータがありません。</div>';
  if (!data.rows.length) {
    return f.grade === 3 && !data.third_years ? '<div class="empty">3年生は引退しました。</div>'
      : '<p class="muted empty-hint">条件に合う選手がいません。</p>';
  }
  const kind = view === "overall" ? f.kind : view === "position" ? (f.position === "P" ? "pitcher" : "batter") : null;
  const mains = kind ? data.main_abilities[kind] : [];
  const scoreLabel = view === "position" ? `${(data.positions.find(([p]) => p === f.position) || [])[1] || ""}としての総合` : "総合";
  const note = view === "position" ? "主な守備位置がその位置の選手を、その位置の重みで出した総合の順に並べます。"
    : view === "featured" ? "有望な新入生か、主な能力のどれかがSの選手です（総合の高い順）。"
    : "今日の能力を重みで合わせた総合の順に並べます（球速は総合に入れません）。";
  return `<p class="muted record-note">${esc(note)}名前を押すと選手の詳細を開きます。</p>
    <table class="list zebra rankings"><thead><tr><th class="n">順位</th><th>名前</th><th>学校</th><th>都道府県</th><th class="n">学年</th><th>守備位置</th>
      <th class="n">${esc(scoreLabel)}</th>${view === "featured" ? "<th>注目の理由</th><th>主な能力</th>" : mains.map(([, label]) => `<th class="n">${esc(label)}</th>`).join("")}</tr></thead>
    <tbody>${data.rows.map((r) => `<tr><td class="n">${r.place}</td>
      <td><span class="link" data-player="${esc(r.player_id)}" data-player-school="${esc(r.school_id)}">${esc(r.name)}</span></td>
      <td><span class="link" data-school="${esc(r.school_id)}">${esc(r.school_name)}</span></td><td>${esc(r.prefecture)}</td>
      <td class="n">${r.grade}</td><td>${esc(r.position_label)}</td><td class="n strong">${r.score.toFixed(1)}</td>
      ${view === "featured" ? `<td>${r.reason_labels.map((t) => `<span class="badge">${esc(t)}</span>`).join(" ")}</td>
        <td>${data.main_abilities[r.position === "P" ? "pitcher" : "batter"].map(([k, label]) => `<span class="ar-ability">${esc(label)} ${arPlayerValue(r.values[k])}</span>`).join("")}</td>`
        : mains.map(([k]) => `<td class="n">${arPlayerValue(r.values[k])}</td>`).join("")}</tr>`).join("")}</tbody></table>
    ${arMore(data.rows.length, data.total, "人")}`;
}

async function renderAbilityRankings(content) {
  const requested = JSON.stringify(state.abilityRankings);
  const data = await call("ability_rankings", state.abilityRankings);
  if (requested !== JSON.stringify(state.abilityRankings)) return;
  if (!data || state.page !== "ability_rankings") return;
  state.abilityRankings = { ...data.filters };
  refreshLocation();
  const f = data.filters;
  const opt = (value, text, on) => `<option value="${esc(value)}" ${String(on ?? "") === String(value) ? "selected" : ""}>${esc(text)}</option>`;
  const select = (key, label, items) => `<label>${label}<select id="ar-${key}">${items.map(([v, t]) => opt(v, t, f[key])).join("")}</select></label>`;
  const teams = f.view === "teams";
  const view = f.team_view;
  let bar = "", body;
  if (!teams) {
    const pview = f.player_view;
    bar = `<div class="chips">${AR_PLAYER_VIEWS.map(([k, label]) => `<button class="chip ${pview === k ? "on" : ""}" data-ar-pview="${k}">${label}</button>`).join("")}</div>`;
    if (pview === "overall") bar += `${select("kind", "種類", [["batter", "野手"], ["pitcher", "投手"]])}`;
    if (pview === "position") bar += `${select("position", "守備位置", data.positions || [])}`;
    bar += `${select("grade", "学年", AR_GRADES)}`;
    body = data.status === "unavailable" ? '<div class="empty">部員のデータがありません。</div>'
      : data.status === "computing" ? '<div class="empty">能力を計算中です…</div>' : arPlayers(data);
  } else {
    bar = `<div class="chips">${AR_TEAM_VIEWS.map(([k, label]) => `<button class="chip ${view === k ? "on" : ""}" data-ar-tview="${k}">${label}</button>`).join("")}</div>`;
    if (["overall", "gap"].includes(view)) {
      bar += `${select("region", "地区", [["", "すべて"], ...data.regions])}
        ${select("prefecture", "都道府県", [["", "すべて"], ...data.prefectures])}`;
    }
    if (view === "competition" && data.competitions) {
      bar += `${select("competition_id", "大会", data.competitions.map((c) => [c.competition_id, c.name + (c.decided ? "" : "（未定）")]))}`;
    }
    if (data.status === "unavailable") {
      body = '<div class="empty">部員のデータがありません。</div>';
    } else if (data.status === "computing") {
      body = '<div class="empty">学校の能力を計算中です…</div>';
    } else if (view === "overall") {
      body = `<p class="muted record-note">今日の部員から出した学校の能力です（部員が9人に満たない学校は出しません）。見出しを押すと並べ替えます。</p>
        ${data.rows.length ? arTeamTable(data, data.rows, Boolean(f.prefecture)) : '<p class="muted empty-hint">条件に合う学校がありません。</p>'}
        ${arMore(data.rows.length, data.total)}`;
    } else if (view === "gap") {
      const note = `全国の評判の順位と総合の順位が${data.min_places}位以上離れた学校です。`;
      body = !data.has_reputation ? '<div class="empty">評判がありません。</div>'
        : `<div class="ar-gap">${arGapTable("ダークホース（評判より強い）", data.dark_horse, note + "総合の順位の方が高い学校。")}
          ${arGapTable("名前負け（評判より弱い）", data.underperformer, note + "総合の順位の方が低い学校。")}</div>`;
    } else if (view === "strength") {
      const colors = Object.fromEntries(Object.entries(data.map.classes).map(([code, c]) => [code, c == null ? RANK_EMPTY : RANK_COLORS[c]]));
      const values = Object.fromEntries(Object.entries(data.map.values).map(([code, v]) => [code, v == null ? "" : v.toFixed(1)]));
      const legend = data.map.bounds.length ? `<span class="muted">平均</span>${data.map.bounds.map(([lo, hi], i) =>
        `<span class="rank-key"><i style="background:${RANK_COLORS[i].bg}"></i>${lo.toFixed(1)}〜${hi.toFixed(1)}</span>`).join("")}` : "";
      body = `<p class="muted record-note">都道府県ごとの、総合の上位${data.top_n}校の平均です（${data.top_n}校に満たない県はある学校だけ）。都道府県・マスを押すと、その県の学校の総合の表に移ります。</p>
        <div class="rank-split"><table class="list zebra rankings"><thead><tr><th class="n">順位</th><th>都道府県</th><th class="n">平均</th><th>1位の学校</th><th class="n">総合</th></tr></thead>
        <tbody>${data.strength.map((r) => `<tr><td class="n">${r.place}</td><td><span class="link" data-ar-pref="${esc(r.prefecture_code)}">${esc(r.prefecture)}</span></td>
          <td class="n strong">${r.average.toFixed(1)}</td><td><span class="link" data-school="${esc(r.top_school_id)}">${esc(r.top_school_name)}</span></td>
          <td class="n">${rankHtml(r.top_overall)} <span class="muted">${r.top_overall.toFixed(1)}</span></td></tr>`).join("")}</tbody></table>
        <div class="panel rank-map"><h3>都道府県の強さ</h3>${tileMapHtml({ colors, values, legend })}</div></div>`;
    } else {
      body = !data.competitions.length ? '<div class="empty">今年度の全国大会がありません。</div>'
        : !data.decided ? '<div class="empty">まだ出場校が決まっていません。</div>'
        : `<p class="muted record-note">選んだ大会の出場校を、今日の部員の能力で並べます。見出しを押すと並べ替えます。</p>
          ${arTeamTable(data, data.rows, false)}${arMore(data.rows.length, data.total)}`;
    }
  }
  content.innerHTML = `<div class="head"><h2>能力ランキング</h2>
      <div class="tabs"><button class="tab ${teams ? "on" : ""}" data-ar-view="teams">チーム</button>
      <button class="tab ${teams ? "" : "on"}" data-ar-view="players">選手</button></div></div>
    <div class="filters">${bar}</div>
    <div class="scroll">${body}</div>`;
  const change = (patch) => { Object.assign(state.abilityRankings, patch, { limit: 0 }); renderPage(); };
  content.querySelectorAll("[data-ar-view]").forEach((b) => b.addEventListener("click", () => change({ view: b.dataset.arView })));
  content.querySelectorAll("[data-ar-pview]").forEach((b) => b.addEventListener("click", () => change({ player_view: b.dataset.arPview })));
  content.querySelectorAll("[data-ar-tview]").forEach((b) => b.addEventListener("click", () => change({ team_view: b.dataset.arTview })));
  content.querySelectorAll("[data-ar-sort]").forEach((th) => th.addEventListener("click", () => change({ sort_key: th.dataset.arSort })));
  for (const key of ["region", "prefecture", "competition_id", "kind", "position", "grade"]) {
    const el = $("ar-" + key);
    if (el) el.addEventListener("change", (e) => change({ [key]: e.target.value, ...(key === "region" ? { prefecture: "" } : {}) }));
  }
  const toPrefecture = (code) => change({ team_view: "overall", prefecture: code, region: "" });
  content.querySelectorAll("[data-ar-pref]").forEach((a) => a.addEventListener("click", () => toPrefecture(a.dataset.arPref)));
  content.querySelectorAll(".rank-map [data-map-pref]").forEach((b) => b.addEventListener("click", () => {
    const t = mapTile(b.dataset.mapPref);
    if (t) toPrefecture(t.prefecture);
  }));
  content.querySelectorAll(".link[data-school]").forEach((a) => a.addEventListener("click", () => openSchool(a.dataset.school)));
  bindPlayerLinks(content);
  content.querySelectorAll(".ar-more").forEach((b) => b.addEventListener("click", () => {
    state.abilityRankings.limit = f.limit + data.page_size;
    renderPage();
  }));
  if (data.status === "computing") {
    clearTimeout(renderAbilityRankings.retry);
    renderAbilityRankings.retry = setTimeout(() => {
      if (state.page === "ability_rankings" && !state.busy) renderPage();
    }, 4000);
  }
}

async function renderRecords(content) {
  if (["best8", "entrants"].includes(state.recordsTab)) return renderBest8(content);
  if (state.recordsTab === "players") return renderPlayerRecords(content);
  if (state.recordsTab === "rankings") return renderRankings(content);
  const data = await call("records", state.recordsYear || null);
  if (!data) return;
  state.recordsYear = data.school_year;
  refreshLocation();
  const pref = (name) => esc((name || "").replace(/[都府県]$/, ""));
  const school = (e) => `<span class="s"><span class="link" data-school="${esc(e.school_id)}">${esc(e.name)}</span><small class="pref">${pref(e.prefecture)}</small>${basisTag(e.basis_label)}</span>`;
  // 「12回目」と内訳（実際の記録＋ゲーム内）。代表に決まってまだ試合をしていない学校は、
  // これから出る1回を足す（今日の見出しの「〇回目の夏の甲子園へ」と同じ数え方）
  const breakdown = (c) => c.actual ? `実際${c.actual}＋ゲーム${c.game}` : "";
  const nth = (c, played) => {
    if (!c) return "";
    const count = played ? c : { total: c.total + 1, actual: c.actual, game: c.game + 1 };
    if (count.total === 1) return '<span class="num first">初出場</span>';
    return `<span class="num">${count.total}回目</span>${count.actual ? `<small class="pref breakdown">${breakdown(count)}</small>` : ""}`;
  };
  const nationals = data.nationals.map((n) => {
    const champ = (n.groups["優勝"] || [])[0];
    const rest = BEST8_COLUMNS.filter(([f]) => f !== "優勝" && (n.groups[f] || []).length)
      .map(([f, label]) => `<span>${finishBadge(f, label)}</span><div>${n.groups[f].map(school).join("")}</div>`).join("");
    return `<div class="panel ${segClass("", n.competition_name)}"><h3>${esc(n.competition_name)}${n.started && !n.finished ? '<span class="badge active">開催中</span>' : ""}</h3>
      ${champ ? `<div class="national-champ"><span class="badge b-top">優勝</span><span class="link" data-school="${esc(champ.school_id)}">${esc(champ.name)}</span><span class="muted">${pref(champ.prefecture)}</span>${basisTag(champ.basis_label)}
        ${champ.championship_count ? `<span class="muted" title="${breakdown(champ.championship_count)}">${champ.championship_count.total === 1 ? "初優勝" : `${champ.championship_count.total}回目の優勝`}</span>` : ""}</div>` : ""}
      ${rest ? `<div class="national-rest">${rest}</div>` : ""}
      ${champ || rest ? "" : `<p class="muted note">${n.started ? "ベスト8が決まると、ここに出ます。" : "まだ行われていません。"}</p>`}</div>`;
  }).join("");
  const reps = data.representatives.map((r) => `<tr><td>${esc(r.area.replace(/大会$/, ""))}</td>
    <td>${r.school_id ? `<span class="link strong" data-school="${esc(r.school_id)}">${esc(r.name)}</span>` : '<span class="muted">未定</span>'}</td>
    <td>${nth(r.appearance, r.koshien)}</td>
    <td>${finishBadge(r.koshien)}</td></tr>`).join("");
  const senbatsu = data.senbatsu.map((r) => `<tr><td>${pref(r.prefecture)}</td><td><span class="link strong" data-school="${esc(r.school_id)}">${esc(r.name)}</span>${basisTag(r.basis_label)}</td><td>${nth(r.appearance, r.finish)}</td><td>${finishBadge(r.finish)}</td></tr>`).join("");
  content.innerHTML = `<div class="head"><h2>記録</h2>${recordsTabs()}
      <select id="r-year" aria-label="年度">${data.years.map((y) => `<option value="${y}" ${y === data.school_year ? "selected" : ""}>${y}年度</option>`).join("")}</select></div>
    <div class="scroll">
      <div class="nationals">${nationals}</div>
      <div class="split">
        <div class="panel"><h3>夏の代表校</h3><table class="list"><tr><th>地区</th><th>代表校</th><th>出場</th><th>甲子園</th></tr>${reps}</table></div>
        <div class="panel"><h3>選抜の出場校</h3>${senbatsu ? `<table class="list"><tr><th>都道府県</th><th>学校</th><th>出場</th><th>成績</th></tr>${senbatsu}</table>` : '<p class="muted note">秋の大会の結果から選ばれると、ここに出ます。</p>'}</div>
      </div>
    </div>`;
  bindRecordsTabs(content);
  $("r-year").addEventListener("change", (e) => { state.recordsYear = Number(e.target.value); renderPage(); });
  content.querySelectorAll(".link[data-school]").forEach((a) => a.addEventListener("click", () => openSchool(a.dataset.school)));
}

// ---- 大会：一覧 → トーナメント表 ----

const chipGroup = (items, key, value) => `<div class="chips" role="group">${items.map(([v, label]) =>
  `<button type="button" class="chip${v === value ? " on" : ""}" data-key="${key}" data-value="${v}" aria-pressed="${v === value}">${label}</button>`).join("")}</div>`;
const COMPETITION_GROUPS = [["active", "開催中"], ["upcoming", "これから"], ["completed", "終了"]];

async function renderCompetitions(content) {
  const view = state.competitions.view;
  if (view) return renderBracketPage(content, view);
  const f = state.competitions.filter;
  if (!f.year) f.year = String(state.header.school_year);
  // 閉じた年度（前の年度）も選べる。見るだけ
  let data = await call("competitions", f.year);
  if (!data) return;
  if (!data.school_years.map(String).includes(f.year)) {
    f.year = String(state.header.school_year);
    data = await call("competitions", f.year);
    if (!data) return;
  }
  const years = data.school_years.map((y) => `<option value="${y}" ${String(y) === f.year ? "selected" : ""}>${y}年度</option>`).join("");
  const rows = data.competitions.filter((c) =>
    String(c.school_year) === f.year && (!f.segment || c.segment === f.segment) && (!f.level || c.level === f.level)
    && (!f.pref || c.prefectures.includes(f.pref)));
  const prefOptions = (state.tileMap ? state.tileMap.prefectures : []).map(([code, name]) => `<option value="${code}" ${code === f.pref ? "selected" : ""}>${esc(name)}</option>`).join("");
  // 期間は1年度（4月〜3月）の帯で出す。今日の位置に赤い線
  const first = Date.UTC(Number(f.year), 3, 1), days = (Date.UTC(Number(f.year) + 1, 3, 1) - first) / 864e5;
  const at = (iso) => Math.max(0, Math.min(100, ((Date.parse(iso) - first) / 864e5) / days * 100));
  const today = String(state.header.school_year) === f.year ? at(state.header.date) : null;
  const now = today === null ? "" : `<i class="now" style="left:${today.toFixed(2)}%"></i>`;
  const shortDate = (iso) => iso ? iso.slice(5).split("-").map(Number).join("/") : "";
  const known = new Set(COMPETITION_GROUPS.map(([k]) => k));
  const line = (c) => `<tr class="click ${segClass(c.segment)}${c.level === "national" ? " national" : ""}" data-year="${c.school_year}" data-id="${esc(c.competition_id)}">
        <td class="name" title="${esc(c.name)}">${esc(c.short_name)}</td><td class="muted">${esc(c.level_label)}</td>
        <td class="dates">${c.start_date ? `${shortDate(c.start_date)} 〜 ${shortDate(c.end_date)}` : ""}</td>
        <td class="track" title="${fmtDate(c.start_date)} 〜 ${fmtDate(c.end_date)}">${c.start_date ? `<span class="bar ${known.has(c.status) ? c.status : "upcoming"}" style="left:${at(c.start_date).toFixed(2)}%;width:${(at(c.end_date) - at(c.start_date) + 100 / days).toFixed(2)}%"></span>` : ""}${now}</td>
        <td class="champ">${esc(c.champion_name)}</td></tr>`;
  const groups = [...COMPETITION_GROUPS, ["", "ほか"]].map(([key, label]) => {
    const items = rows.filter((c) => key ? c.status === key : !known.has(c.status));
    return items.length ? `<tr class="group"><td colspan="5">${label} <span class="muted num">${items.length}大会</span></td></tr>${items.map(line).join("")}` : "";
  }).join("");
  content.innerHTML = `<div class="head"><h2>大会</h2>
      <select id="c-year" aria-label="年度">${years}</select>
      ${chipGroup(SEGMENTS, "segment", f.segment)}${chipGroup(LEVELS, "level", f.level)}
      <select id="c-pref" title="都道府県の大会と、その都道府県が出る地区大会"><option value="">すべての都道府県</option>${prefOptions}</select>
      <button class="btn small" type="button" id="c-map">地図から選ぶ</button>
      <div class="spacer"></div><span class="muted num">${rows.length}大会</span></div>
    <div class="scroll"><div class="gantt"><table class="list"><colgroup><col style="width:200px"><col style="width:76px"><col style="width:112px"><col><col style="width:170px"></colgroup>
      <thead><tr><th>大会</th><th>区分</th><th>期間</th><th class="axis"><div class="months">${[4, 5, 6, 7, 8, 9, 10, 11, 12, 1, 2, 3].map((m) => `<span>${m}月</span>`).join("")}</div>${today === null ? "" : `<b class="now" style="left:${today.toFixed(2)}%">今日</b>`}</th><th>優勝</th></tr></thead>
      <tbody>${groups || '<tr><td colspan="5" class="empty">条件に合う大会はありません。</td></tr>'}</tbody></table></div></div>`;
  $("c-year").addEventListener("change", (e) => { f.year = e.target.value; renderPage(); });
  $("c-pref").addEventListener("change", (e) => { f.pref = e.target.value; renderPage(); });
  $("c-map").addEventListener("click", async () => {
    const picked = await pickFromMap({ title: "地図から都道府県を選ぶ", prefecture: f.pref });
    if (!picked) return;
    f.pref = picked.prefecture;
    renderPage();
  });
  content.querySelectorAll(".chip").forEach((b) => b.addEventListener("click", () => {
    f[b.dataset.key] = b.dataset.value;
    renderPage();
  }));
  content.querySelectorAll("tr.click").forEach((tr) => tr.addEventListener("click", () => {
    state.competitions.view = { year: Number(tr.dataset.year), id: tr.dataset.id };
    renderPage();
  }));
}

async function renderBracketPage(content, view) {
  const data = await call("bracket", view.year, view.id);
  if (!data) {
    // 開いていた大会が見られないとき（記録のない年度など）は大会の一覧に戻す
    if (state.busy) return;
    state.competitions.view = null;
    return renderCompetitions(content);
  }
  state.bracket = data;
  const c = data.competition;
  const tab = view.tab === "entrants" ? "entrants" : "bracket";
  content.innerHTML = `<div class="head">
      <button class="btn small" id="b-back">← 大会の一覧</button>
      <h2 title="${esc(c.name)}">${esc(c.name)}</h2>${c.status === "completed" ? (c.champion_id ? `<span class="head-champ"><span class="badge b-top">優勝</span> ${teamHtml(data.names[c.champion_id] || c.champion_name)}</span>` : "") : `<span class="badge ${c.status}">${esc(c.status_label)}</span>`}
      ${data.entrants.length ? `<div class="tabs">${[["bracket", "トーナメント表"], ["entrants", "出場校一覧"]].map(([key, label]) =>
        `<button class="tab ${tab === key ? "on" : ""}" data-btab="${key}">${label}</button>`).join("")}</div>` : ""}
      <div class="spacer"></div>
      ${tab === "entrants" ? "" : `<div class="chips"><button class="chip" id="z-out" title="縮小（Ctrl＋ホイールでも）" aria-label="縮小">−</button>
      <button class="chip" id="z-fit" title="全体が入る大きさにする。もう一度押すと元の大きさ">全体</button>
      <button class="chip" id="z-in" title="拡大（Ctrl＋ホイールでも）" aria-label="拡大">＋</button></div>`}
      ${data.main || data.other_matches.length ? `<button class="btn small ghost" id="b-ai" title="AI（ChatGPT・Claudeなど）に読ませる形で、出場校・試合・個人成績などをフォルダに書き出します">AI分析用に出力</button>` : ""}</div>
    ${tab === "entrants" ? entrantsView(data.entrants) : `<div class="body">
      <div class="paper-wrap" id="paper-wrap"></div>
      <aside class="side bracket-side" id="b-side" hidden></aside>
    </div>`}`;
  $("b-back").addEventListener("click", () => { state.competitions.view = null; renderPage(); });
  $("b-ai")?.addEventListener("click", () => exportAi("competition", { school_year: view.year, competition_id: view.id }));
  content.querySelectorAll("[data-btab]").forEach((b) => b.addEventListener("click", () => {
    view.tab = b.dataset.btab;
    renderPage();
  }));
  if (view.tab === "entrants") {
    content.querySelectorAll(".erow").forEach((row) => row.addEventListener("click", () => showEntrant(view, row.dataset.entrant)));
    const first = data.entrants.find((r) => r.school_id === view.entrant) || data.entrants[0];
    if (first) showEntrant(view, first.school_id);
    return;
  }
  $("z-in").addEventListener("click", () => setZoom(state.zoom * 1.2));
  $("z-out").addEventListener("click", () => setZoom(state.zoom / 1.2));
  $("z-fit").addEventListener("click", fitZoom);
  $("paper-wrap").addEventListener("wheel", (e) => {
    if (!e.ctrlKey) return;
    e.preventDefault();
    setZoom(state.zoom * (e.deltaY < 0 ? 1.1 : 1 / 1.1));
  }, { passive: false });
  drawPaper();
  if (view.focus) selectMatch(view.focus, true);
}

// 全国大会の出場校一覧：左に一覧（2列、スクロールなしで全校）、右に選んだ学校の詳細
function entrantsView(rows) {
  const perColumn = Math.ceil(rows.length / 2);
  return `<div class="body">
    <div class="elist" style="grid-template-rows:repeat(${perColumn},1fr)">
      ${rows.map((r) => `<div class="erow" data-entrant="${esc(r.school_id)}">
        <span class="ename" title="${esc(r.name)}">${esc(r.name)}</span>
        ${r.basis_label ? `<span class="basis">${esc(r.basis_label)}</span>` : ""}
        <span class="ecount${r.appearance_label.endsWith("初出場") ? " first" : ""}" title="${esc(r.appearance_label)}">${esc(r.appearance_label)}</span>
        <span class="area-tag ${esc(r.region_id)}">${esc(r.area)}</span>
      </div>`).join("")}
    </div>
    <aside class="side school-side" id="e-side"></aside>
  </div>`;
}

async function showEntrant(view, schoolId) {
  document.querySelectorAll(".erow").forEach((row) => row.classList.toggle("on", row.dataset.entrant === schoolId));
  const d = await call("entrant", view.year, view.id, schoolId);
  const side = $("e-side");
  if (!d || !side) return;
  view.entrant = schoolId;
  drawSchoolSide(side, d, { noAbilities: "能力は今の年度の大会だけ出ます", noResults: "予選の成績はありません" });
}

// 学校の右の欄（出場校一覧と学校一覧で共通）：総合ランク・レーダー・チームの成績・大会ごとの勝ち上がり
function drawSchoolSide(side, d, { noAbilities, noResults }) {
  const a = d.abilities;
  const st = d.stats;
  const avg = (v) => v === null ? "—" : v.toFixed(3).replace(/^0/, "");
  const results = d.results.map((r) => `<h4>${esc(r.competition_name)}${unionNote(r)}<span class="muted">${esc(r.finish)}（${r.wins}勝${r.losses}敗）</span></h4>
    <table class="list egames">${r.games.map((g) => `<tr class="click" data-cid="${esc(g.competition_id)}" data-mid="${esc(g.match_id)}">
      <td title="${esc(g.round_name)}">${esc(g.round_name)}</td><td class="${g.won ? "mark-w" : "mark-l"}">${g.won ? "○" : "●"}</td>
      <td class="num">${g.score === null ? "" : `${g.score}-${g.opponent_score}`}</td><td title="${esc(g.opponent_name)}">${esc(g.opponent_name)}</td></tr>`).join("")}</table>`).join("");
  side.innerHTML = `<div class="who"><h3>${esc(d.name)}</h3><span class="muted">${esc(d.prefecture)}・${esc(d.ownership)}</span><span class="spacer"></span><button class="btn small side-school">学校の詳細へ</button></div>
    ${d.official_name !== d.name ? `<div class="muted" style="font-size:12.5px">${esc(d.official_name)}</div>` : ""}
    ${a ? `<div class="radar-row">${abilityRadar(a)}<div class="overall-rank"><span>総合</span>${rankHtml(a.overall)}</div></div>`
      : `<p class="muted">${esc(noAbilities)}</p>`}
    <div class="estats"><span>チーム打率<b class="num">${avg(st.batting_average)}</b></span><span>本塁打<b class="num">${st.home_runs ?? "—"}</b></span><span>防御率<b class="num">${st.era === null ? "—" : st.era.toFixed(2)}</b></span></div>
    ${results || `<p class="muted">${esc(noResults)}</p>`}`;
  side.querySelector(".side-school").addEventListener("click", () => openSchool(d.school_id));
  side.querySelectorAll("tr.click").forEach((tr) => tr.addEventListener("click", () => openMatch(d.school_year, tr.dataset.cid, tr.dataset.mid)));
}

function setZoom(zoom) {
  state.zoom = Math.min(2, Math.max(0.25, zoom));
  drawPaper();
}

// 全体が入る大きさ ⇔ 元の大きさ
function fitZoom() {
  const wrap = $("paper-wrap"), row = wrap && wrap.querySelector(".paper-row");
  if (!row) return;
  if (state.zoom < 1) return setZoom(1);
  const width = [...row.children].reduce((sum, e) => sum + e.getBoundingClientRect().width, 0) / state.zoom;
  const height = row.getBoundingClientRect().height / state.zoom;
  setZoom(Math.min(1, (wrap.clientHeight - 80) / height, (wrap.clientWidth - 76) / width));
}

const ROW = 23, NAME_W = 130, COL_W = 46, WIDE_COL_W = 64, HEAD_H = 26;
// これより多い学校の大会は、新聞の組み合わせ表のように左右に分ける
const TWO_SIDED_ROWS = 16;

function drawPaper() {
  const data = state.bracket;
  const wrap = $("paper-wrap");
  const paper = document.createElement("div");
  paper.className = "paper";
  const name = (id) => data.names[id] || "";
  const main = data.main;
  if (!main) {
    paper.innerHTML = '<p class="muted">本大会の組み合わせはまだ決まっていません。</p>';
  } else {
    paper.innerHTML = `<div class="paper-legend"><span><i></i>勝ち上がり</span><span>線の交わる点を押すとスコア、校名を押すとその学校の勝ち上がりを出します</span>${
      main.rows.some((row) => row.seed) ? "<span>①②…はシード順</span>" : ""}</div>`;
    paper.append(bracketRow(main, name, data.basis_labels || {}));
  }
  wrap.replaceChildren(paper);
  placeBasisTags(paper);
  if (data.other_matches.length) wrap.append(otherMatches(data.other_matches, name));
  // 拡大・縮小で描き直しても、選んでいる試合の印は残す
  const focus = state.competitions.view && state.competitions.view.focus;
  if (focus) markMatch(focus);
}

// 組み合わせ表：学校が多い大会は左右から中央へ勝ち上がり、中央に決勝と優勝校を置く。
// 準々決勝から抽選し直す大会（夏の甲子園）は、中央に抽選後の試合を下から順に積む
function bracketRow(main, name, basis) {
  const row = document.createElement("div");
  row.className = "paper-row";
  row.style.zoom = state.zoom;
  const later = main.later_rounds || [];
  const split = main.rows.length > TWO_SIDED_ROWS ? bracketSplit(main, later.length > 0) : null;
  if (!split) {
    row.append(bracketHalf(main, main.rows, main.matches, name, basis, { rounds: main.total_rounds, champion: true, col: WIDE_COL_W }));
    if (later.length) row.append(laterRounds(later, name, main.champion_after_draw));
    if (main.third_place) row.append(aside(laterRounds([main.third_place], name)));
    return row;
  }
  const { final, top } = split;
  const part = (list, low) => list.filter((e) => (e.y < split.at) === low);
  const rounds = final ? main.total_rounds - 1 : main.total_rounds;
  const inner = main.matches.filter((m) => m !== final);
  // 決勝に出る左右の線が同じ高さで向かい合うように、上にある側の山を下げる
  const reach = final ? [...final.children].sort((a, b) => a.y - b.y).map((c, i) => c.y - top[i]) : [0, 0];
  const shift = reach.map((y) => Math.max(...reach) - y);
  const start = top.map((y, i) => y - shift[i]);
  const count = Math.max(...[true, false].map((low, i) => part(main.rows, low).length + shift[i]));
  const half = (low) => bracketHalf(main, part(main.rows, low), part(inner, low), name, basis,
    { rounds, mirror: !low, y0: start[low ? 0 : 1], count, col: COL_W });
  row.append(half(true));
  row.append(final ? finalCenter(main, final, name, start, count) : laterRounds(later, name, main.champion_after_draw));
  row.append(half(false));
  return row;
}

function aside(node) {
  node.classList.replace("paper-later", "paper-aside");
  return node;
}

// 左右に分ける位置。決勝の片方の山がどの行までかを、試合をたどって求める
function bracketSplit(main, redraw) {
  const key = (round, y) => `${round}|${y.toFixed(4)}`;
  const byPlace = new Map(main.matches.map((m) => [key(m.round, m.y), m]));
  const span = (node) => {
    const m = node.children ? node : node.round ? byPlace.get(key(node.round, node.y)) : null;
    if (!m) return [node.y, node.y];
    const parts = m.children.map(span);
    return [Math.min(...parts.map((p) => p[0])), Math.max(...parts.map((p) => p[1]))];
  };
  const roots = main.matches.filter((m) => m.round === main.total_rounds).sort((a, b) => a.y - b.y);
  // 抽選し直す大会は、左右の学校の数がなるべく同じになる山で分ける
  const half = (main.rows[0].y + main.rows[main.rows.length - 1].y) / 2;
  const cut = redraw ? roots.map((m, i) => [Math.abs(span(m)[1] + 0.5 - half), i + 1]).sort((a, b) => a[0] - b[0])[0]?.[1] : 0;
  const sides = redraw ? [roots.slice(0, cut), roots.slice(cut)]
    : roots.length === 1 ? [...roots[0].children].sort((a, b) => a.y - b.y).map((c) => [c]) : [];
  if (sides.length !== 2 || sides.some((s) => !s.length)) return null;
  const [left, right] = sides.map((nodes) => nodes.map(span));
  const at = (Math.max(...left.map((s) => s[1])) + Math.min(...right.map((s) => s[0]))) / 2;
  return { at, final: redraw ? null : roots[0], top: [Math.min(...left.map((s) => s[0])), Math.min(...right.map((s) => s[0]))] };
}

// 組み合わせ表の片側（mirror なら右側：校名を右端に置き、左へ勝ち上がる）
function bracketHalf(main, rows, matches, name, basis, { rounds, mirror = false, y0 = 0, count = rows.length, champion = false, col }) {
  const svg = svgEl("svg");
  // 校名の欄は、いちばん長い校名（添え書きを含む）に合わせる
  const nameWidth = (row) => {
    const [school, note] = teamParts(name(row.school_id));
    return school.length * 13 + (note ? note.length * 11 + 5 : 0) + (row.seed ? 16 : 0) + (basis[row.school_id] ? basis[row.school_id].length * 11 + 14 : 0);
  };
  const nameW = Math.max(NAME_W, Math.min(320, Math.max(0, ...rows.map(nameWidth)) + 14));
  const winner = champion ? main.champion_id : "";
  const winnerW = champion ? Math.max(120, winner ? name(winner).length * 15 + 50 : 0) : 0;
  const width = nameW + rounds * col + winnerW, height = HEAD_H + count * ROW + 8;
  const flip = (x) => mirror ? width - x : x;
  const X = (round) => flip(nameW + round * col);
  const Y = (y) => HEAD_H + (y - y0) * ROW + ROW / 2;
  const outside = mirror ? "start" : "end"; // 校名・スコアを線の手前にそろえる向き
  const back = mirror ? 1 : -1; // 勝ち上がる向きと反対
  for (const [k, v] of Object.entries({ viewBox: `0 0 ${width} ${height}`, width, height })) svg.setAttribute(k, v);
  main.round_names.slice(0, rounds).forEach((label, i) =>
    svg.append(svgEl("text", { x: X(i + 1) + back * 3, y: 13, "text-anchor": outside, class: "rlabel",
      ...(label.length > 3 && col < 50 ? { textLength: col - 7, lengthAdjust: "spacingAndGlyphs" } : {}) }, label)));
  const lines = svgEl("g"), texts = svgEl("g"), hits = svgEl("g");
  svg.append(lines, texts, hits);
  const lost = new Set(matches.filter((m) => m.winner_id).flatMap((m) => m.children.map((c) => c.school_id).filter((id) => id && id !== m.winner_id)));
  for (const row of rows) {
    const text = svgEl("text", {
      x: flip(nameW - 7), y: Y(row.y) + 4.5, "text-anchor": outside,
      class: `tname${row.school_id === main.champion_id ? " champion" : lost.has(row.school_id) ? " out" : ""}`,
    });
    // シードの学校は校名の前に小さく番号（第1シード＝①）
    if (row.seed) text.append(svgEl("tspan", { class: "seed" }, seedMark(row.seed) + " "));
    // 選抜の21世紀枠・神宮枠の札は、描いたあとに placeBasisTags で校名の外側に置く
    if (basis[row.school_id]) Object.assign(text.dataset, { basis: basis[row.school_id], side: mirror ? "right" : "left" });
    const [school, note] = teamParts(name(row.school_id));
    text.append(document.createTextNode(school));
    if (note) text.append(svgEl("tspan", { class: "p", dx: 4 }, note));
    text.addEventListener("click", () => trace(row.school_id));
    texts.append(text);
  }
  for (const m of matches) {
    const x = X(m.round), ym = Y(m.y);
    for (const child of m.children) {
      const yc = Y(child.y), win = !!m.winner_id && child.school_id === m.winner_id;
      bracketLine(lines, X(child.round), yc, x, yc, win, child.school_id);
      bracketLine(lines, x, yc, x, ym, win, child.school_id);
      bracketScore(texts, x + back * 4, yc - 3, outside, child.score, win);
    }
    bracketHit(hits, m, x, ym);
  }
  if (winner) {
    const yf = Y(main.final_y), xf = X(rounds);
    bracketLine(lines, xf, yf, xf + 24, yf, true, winner);
    const text = svgEl("text", { x: xf + 30, y: yf + 6, class: "tname champion", style: "font-size:16px" }, teamParts(name(winner))[0]);
    text.addEventListener("click", () => trace(winner));
    texts.append(text);
  }
  return svg;
}

function bracketLine(layer, x1, y1, x2, y2, win, team) {
  layer.append(svgEl("path", {
    d: x1 === x2 ? `M${x1} ${y1}V${y2}` : `M${x1} ${y1}H${x2}`,
    class: "seg" + (win ? " win" : ""), "data-team": team || "",
  }));
}

function bracketScore(layer, x, y, anchor, score, win) {
  if (score === null || score === undefined) return;
  layer.append(svgEl("text", { x, y, "text-anchor": anchor, class: "sc" + (win ? " win" : "") }, score));
}

function bracketHit(layer, m, x, y) {
  layer.append(svgEl("circle", { cx: x, cy: y, r: 2.8, class: "dot" + (m.winner_id ? " win" : "") }));
  const hit = svgEl("rect", { x: x - 10, y: y - 10, width: 20, height: 20, rx: 4, class: "hit", "data-id": m.match_id });
  hit.addEventListener("click", () => selectMatch(m.match_id));
  layer.append(hit);
}

// 左右に分けた表の中央：決勝の線、その上に優勝校、下に3位決定戦。start は左右の表のいちばん上に当たる行
function finalCenter(main, final, name, start, count) {
  const box = document.createElement("div");
  box.className = "paper-center";
  const champion = main.champion_id;
  const label = champion ? teamParts(name(champion))[0] : "";
  const width = Math.max(190, label.length * 26 + 24), height = HEAD_H + count * ROW + 8, cx = width / 2;
  const Y = (y, side) => HEAD_H + (y - start[side]) * ROW + ROW / 2;
  const svg = svgEl("svg", { viewBox: `0 0 ${width} ${height}`, width, height });
  const lines = svgEl("g"), texts = svgEl("g"), hits = svgEl("g");
  svg.append(lines, texts, hits);
  const children = [...final.children].sort((a, b) => a.y - b.y);
  const ends = children.map((c, i) => Y(c.y, i));
  const mid = (ends[0] + ends[1]) / 2;
  const crown = Math.max(78, Math.min(...ends) - 62); // 優勝校の名前の下の端
  children.forEach((c, i) => {
    const win = !!final.winner_id && c.school_id === final.winner_id;
    bracketLine(lines, i ? width : 0, ends[i], cx, ends[i], win, c.school_id);
    bracketLine(lines, cx, ends[i], cx, mid, win, c.school_id);
    bracketScore(texts, cx + (i ? 6 : -6), ends[i] - 4, i ? "start" : "end", c.score, win);
  });
  if (champion) {
    bracketLine(lines, cx, mid, cx, crown, true, champion);
    texts.append(svgEl("text", { x: cx, y: crown - 38, "text-anchor": "middle", class: "rlabel" }, "優勝"));
    const text = svgEl("text", { x: cx, y: crown - 10, "text-anchor": "middle", class: "cname" }, label);
    text.addEventListener("click", () => trace(champion));
    texts.append(text);
  }
  texts.append(svgEl("text", { x: cx + (champion ? 8 : 0), y: Math.min(...ends) - (champion ? 18 : 10), "text-anchor": champion ? "start" : "middle", class: "rlabel" }, final.round_name || "決勝"));
  bracketHit(hits, final, cx, mid);
  box.append(svg);
  if (main.third_place) {
    const third = laterRounds([main.third_place], name);
    third.className = "paper-third";
    third.style.top = `${Math.max(...ends) + 34}px`;
    box.append(third);
  }
  return box;
}

// トーナメント表の校名の外側に、選抜の21世紀枠・神宮枠の札（出場校一覧の札と同じ色・形）。
// 校名の幅は描いたあとでないと分からないので、画面に置いてから並べる
function placeBasisTags(root) {
  root.querySelectorAll("svg text[data-basis]").forEach((text) => {
    const box = text.getBBox();
    const label = text.dataset.basis;
    const w = label.length * 10.5 + 8, h = 15;
    const x = text.dataset.side === "right" ? box.x + box.width + 5 : box.x - w - 5, y = box.y + (box.height - h) / 2;
    const g = svgEl("g", { class: "basis-mark" });
    g.append(svgEl("rect", { x, y, width: w, height: h, rx: 2 }));
    g.append(svgEl("text", { x: x + w / 2, y: y + h - 3.8, "text-anchor": "middle" }, label));
    text.before(g);
  });
}

// シードの番号の丸数字（①〜㊿。それより大きい番号はそのまま）
function seedMark(n) {
  if (n >= 1 && n <= 20) return String.fromCodePoint(0x2460 + n - 1);
  if (n >= 21 && n <= 35) return String.fromCodePoint(0x3251 + n - 21);
  if (n >= 36 && n <= 50) return String.fromCodePoint(0x32B1 + n - 36);
  return `(${n})`;
}

// 前の回戦のあとに抽選する回戦（夏の甲子園の準々決勝から）。抽選前は「抽選待ち」
function laterRounds(rounds, name, champion = "") {
  const box = document.createElement("div");
  box.className = "paper-later";
  const view = state.competitions.view;
  const team = (m, n) => {
    const id = m[`team${n}_id`];
    return `<span class="r${m.winner_id && m.winner_id === id ? " w" : ""}"><span title="${esc(name(id))}">${id ? teamHtml(name(id)) : "未定"}</span><b>${m[`team${n}_score`] ?? ""}</b></span>`;
  };
  // 決勝を上に、下へ準決勝・準々決勝（勝ち上がると上に進む）
  box.innerHTML = `${champion ? `<div class="champ-box"><small>優勝</small><b>${esc(teamParts(name(champion))[0])}</b></div>` : ""}${[...rounds].reverse().map((r) => `<div class="later-round"><h4>${esc(r.round_name)}</h4>
    ${r.drawn ? `<div class="later-cards${r.matches.length > 1 ? "" : " one"}">${r.matches.map((m) => `<button type="button" class="later-match" data-id="${esc(m.match_id)}">
      ${team(m, 1)}${team(m, 2)}${m.match_date ? `<small>${fmtDate(m.match_date)}</small>` : ""}</button>`).join("")}</div>`
      : `<div class="later-wait">${esc(r.wait || (r.matches.length ? `${r.matches.length}試合・抽選待ち` : "抽選待ち"))}</div>`}</div>`).join("")}`;
  box.querySelectorAll(".later-match").forEach((el) => el.addEventListener("click", () =>
    openMatch(view.year, view.id, el.dataset.id)));
  return box;
}

function otherMatches(matches, name) {
  const box = document.createElement("div");
  box.className = "panel others day";
  // 段階ごとにまとめ、試合の一覧と同じ1行の形で並べる
  const rounds = new Map();
  for (const m of matches) rounds.set(m.round_name, [...(rounds.get(m.round_name) || []), m]);
  box.innerHTML = `<h3>予選・シード決めの試合<small class="muted">${matches.length}試合</small></h3>
    ${[...rounds].map(([round, rows]) => `<h4 class="round">${esc(round)}</h4><div class="day-grid">${rows.map((m) =>
      matchRow({ ...m, competition_name: "", team1_name: name(m.team1_id), team2_name: name(m.team2_id), status: m.winner_id ? "completed" : "pending" }, { note: true, day: true })).join("")}</div>`).join("")}`;
  box.querySelectorAll(".mrow").forEach((row) => row.addEventListener("click", () => selectMatch(row.dataset.id)));
  return box;
}

function trace(school) {
  const data = state.bracket;
  const wrap = $("paper-wrap");
  wrap.querySelectorAll(".trace").forEach((e) => e.classList.remove("trace"));
  wrap.querySelectorAll(`path[data-team="${CSS.escape(school)}"]`).forEach((e) => e.classList.add("trace"));
  const name = (id) => data.names[id] || "";
  const games = data.main.matches.filter((m) => m.children.some((c) => c.school_id === school) && m.winner_id);
  showBracketSide(`<h2>${teamHtml(name(school))}</h2>
    <table class="log">${games.map((m) => {
      const me = m.children.find((c) => c.school_id === school);
      const op = m.children.find((c) => c.school_id !== school) || {};
      const won = m.winner_id === school;
      return `<tr><td class="muted">${esc(m.round_name)}</td><td class="r ${won ? "mark-w" : "mark-l"}">${won ? "○" : "●"}</td>
        <td class="num">${me.score ?? ""}-${op.score ?? ""}</td><td>${teamHtml(name(op.school_id))}</td><td><span class="link" data-id="${esc(m.match_id)}">スコア</span></td></tr>`;
    }).join("") || '<tr><td class="muted">まだ試合をしていません</td></tr>'}</table>
    <button type="button" class="btn" id="to-school">学校の詳細へ</button>`);
  $("b-side").querySelectorAll(".link[data-id]").forEach((a) => a.addEventListener("click", () => selectMatch(a.dataset.id)));
  $("to-school").addEventListener("click", () => openSchool(school));
}

// トーナメント表の右の欄。選ぶまでは幅を取らず、選んだら開く（× で閉じる）
function showBracketSide(html) {
  const side = $("b-side");
  if (!side) return;
  side.innerHTML = `<button class="btn small ghost side-close" title="閉じる" aria-label="閉じる">✕</button>${html}`;
  side.hidden = false;
  side.querySelector(".side-close").addEventListener("click", () => { side.hidden = true; });
}

// トーナメント表の中のその試合（交点・抽選で決める回戦の枠・予選の組の行）に印を付ける。
// scroll なら画面の外にあるときそこまで動かす。見つからなければ null
function markMatch(matchId, scroll = false) {
  const wrap = $("paper-wrap");
  if (!wrap) return null;
  wrap.querySelectorAll(".sel[data-id]").forEach((e) => e.classList.remove("sel"));
  const target = wrap.querySelector(`.hit[data-id="${CSS.escape(matchId)}"], .later-match[data-id="${CSS.escape(matchId)}"], .others .mrow[data-id="${CSS.escape(matchId)}"]`);
  if (!target) return null;
  target.classList.add("sel");
  if (scroll) {
    const box = target.getBoundingClientRect(), view = wrap.getBoundingClientRect();
    const outside = box.top < view.top || box.bottom > view.bottom || box.left < view.left || box.right > view.right;
    if (outside) target.scrollIntoView({ block: "center", inline: "center" });
  }
  return target;
}

async function selectMatch(matchId, scroll = false) {
  const data = state.bracket;
  const view = state.competitions.view;
  if (view) {
    view.focus = matchId;
    refreshLocation();
  }
  markMatch(matchId);
  const m = await call("match", data.competition.school_year, data.competition.competition_id, matchId);
  if (!m) return;
  showBracketSide(`<h2>${esc((data.other_matches.find((o) => o.match_id === matchId) || {}).round_name || m.round_name || m.group_name)}</h2>
    <p class="muted">${fmtDate(m.match_date)}</p>
    ${scoreboard(m)}
    ${m.status === "completed" ? `<p><button type="button" class="btn" id="to-match">試合の詳細へ</button></p>` : '<p class="muted">まだ試合をしていません。</p>'}`);
  const link = $("to-match");
  if (link) link.addEventListener("click", () => openMatch(m.school_year, m.competition_id, m.match_id));
  // 得点板の校名から学校の画面へ
  const side = $("b-side");
  if (side) side.querySelectorAll(".board .link[data-school]").forEach((a) => a.addEventListener("click", () => openSchool(a.dataset.school)));
  // 右の欄を開いて表の幅が狭くなってから、外にあれば動かす
  if (scroll) markMatch(matchId, true);
}

// ---- 得点板 ----

// hero：試合の画面の大きな得点板（甲子園のスコアボードのように、左右に先発の打順、中央に得点）
function scoreboard(m, hero = false) {
  const board = m.board || [
    { school_id: m.team1_id, name: m.team1_name, innings: [], runs: m.team1_score },
    { school_id: m.team2_id, name: m.team2_name, innings: [], runs: m.team2_score },
  ];
  // 欄は Python が作る（行わなかった回は出さない・「x」・サヨナラの「1x」）。ない記録は9回まで空欄
  const n = board[0].cells ? board[0].cells.length : Math.max(9, ...board.map((b) => b.innings.length));
  const cellsOf = (b) => b.cells || Array.from({ length: n }, (_, i) => b.innings[i] === null ? (i < b.innings.length ? "x" : "") : (b.innings[i] ?? ""));
  const hasHits = board.some((b) => b.hits !== undefined && b.hits !== null);
  // 右の欄では校名だけにし、入らなければ省略する（マウスを乗せると全部）。回が多くて入らないときは
  // 得点板の中だけ横に動かし、校名と計・安・失は端に留める
  const team = (b) => `<span class="link" data-school="${esc(b.school_id)}" title="${esc(b.name)}（学校の画面へ）">${hero ? teamHtml(b.name) : esc(teamParts(b.name)[0])}</span>${
    hero && b.cells ? `<small class="first-or-last">${b.batting_first ? "先攻" : "後攻"}</small>` : ""}`;
  const rows = board.map((b) => `<tr class="${m.winner_id && m.winner_id !== b.school_id ? "loser" : ""}">
    <td class="team">${team(b)}</td>${cellsOf(b).map((v) => `<td${String(v) === "0" ? ' class="zero"' : ""}>${esc(v)}</td>`).join("")}<td class="total">${b.runs ?? ""}</td>
    ${hasHits ? `<td class="sub hits">${b.hits ?? ""}</td><td class="sub errors">${b.errors ?? ""}</td>` : ""}</tr>`).join("");
  const table = `<div class="board-scroll"><table><tr><th class="team"></th>${Array.from({ length: n }, (_, i) => `<th>${i + 1}</th>`).join("")}
    <th class="total">計</th>${hasHits ? '<th class="sub hits">安</th><th class="sub errors">失</th>' : ""}</tr>${rows}</table></div>`;
  if (!hero) return `<div class="board ${hasHits ? "" : "no-sub"}">${table}${m.called ? `<div class="board-called">${esc(m.called)}</div>` : ""}</div>`;
  const foot = (m.called ? `<span class="board-called">${esc(m.called)}</span>` : "") + decisionsLine(m);
  return `<div class="board hero">
    <div class="hero-grid">${startingLineup(m, board[0].school_id)}${table}${startingLineup(m, board[1].school_id)}</div>
    ${foot ? `<div class="hero-foot">${foot}</div>` : ""}</div>`;
}

// 先発の打順（縦書きの姓と守備位置）。打順に入らない投手（DH制）は最後に置く。記録のない試合は出さない
function startingLineup(m, team) {
  const lineup = m.has_lineup_record && (m.lineups || {})[team];
  if (!lineup) return "<span></span>";
  const players = lineup.players.filter((p) => p.batting_order).sort((a, b) => a.batting_order - b.batting_order);
  if (lineup.pitcher && !lineup.pitcher.batting_order) players.push({ ...lineup.pitcher, position: "投" });
  return `<div class="lineup">${players.map((p) => {
    const surname = p.name.split(/[ 　]/)[0];
    return `<button type="button" title="${esc(p.name)}" data-player="${esc(p.player_id)}" data-player-school="${esc((m.player_schools || {})[p.player_id] || team)}" data-player-year="${m.school_year}">
      <i>${p.batting_order || "&nbsp;"}</i><b class="${surname.length > 3 ? "long" : ""}">${esc(surname)}</b><small>${esc(p.position)}</small></button>`;
  }).join("")}</div>`;
}

// 得点板の下：「勝 〇〇　敗 〇〇　本塁打 〇〇（3回）」。選手名は選手の画面へのリンク
function decisionsLine(m) {
  const link = (p) => playerLink((m.player_schools || {})[p.player_id] || p.school_id, p.player_id, p.name, m.school_year);
  const parts = m.decisions ? [["勝利投手", link(m.decisions.win)], ["敗戦投手", link(m.decisions.loss)]] : [];
  if ((m.home_runs || []).length) parts.push(["本塁打", m.home_runs.map((h) => `${link(h)}（${h.inning}回）`).join("、")]);
  return parts.map(([label, text]) => `<span><span class="muted">${label}</span>${text}</span>`).join("");
}

// ---- 試合：その日の一覧 → 詳細 ----

function openMatch(year, competitionId, matchId) {
  state.matches.detail = { year, competitionId, matchId };
  state.matches.tab = "progress";
  state.page = "matches";
  renderMenu();
  renderPage();
}

// 大会の画面でトーナメント表を開き、その試合に印を付けて右の欄にスコアを出す
function openBracketAt(year, competitionId, matchId) {
  state.competitions.view = { year: Number(year), id: competitionId, tab: "bracket", focus: matchId };
  state.page = "competitions";
  renderMenu();
  renderPage();
}

async function renderMatches(content) {
  if (state.matches.detail) return renderMatchDetail(content, state.matches.detail);
  const data = await call("matches_on", state.matches.date);
  if (!data) return;
  state.matches.date = data.date;
  refreshLocation();
  const groups = {};
  for (const m of data.matches) (groups[m.competition_name] ||= []).push(m);
  // 大会の絞り込みと、大会ごとの枠の開け閉め（画面の状態として覚える。保存しない）
  const names = Object.keys(groups);
  if (state.matches.competition && !names.includes(state.matches.competition)) state.matches.competition = "";
  const pick = state.matches.competition || "";
  const closed = new Set(state.matches.closed || []);
  const shown = Object.entries(groups).filter(([name]) => !pick || name === pick);
  const rounds = (matches) => {
    const out = new Map();
    for (const m of matches) out.set(m.round_name, [...(out.get(m.round_name) || []), m]);
    return [...out];
  };
  content.innerHTML = `<div class="head"><h2>試合</h2>
      <div class="day-nav"><button class="btn small" id="d-prev" ${data.prev_date ? "" : "disabled"}>← 前の試合日</button>
      <b>${fmtDate(data.date)}</b>
      <button class="btn small" id="d-next" ${data.next_date ? "" : "disabled"}>次の試合日 →</button></div>
      ${names.length > 1 ? `<select id="d-comp" aria-label="大会"><option value="">すべての大会</option>${names.map((n) => `<option value="${esc(n)}" ${n === pick ? "selected" : ""}>${esc(n)}（${groups[n].length}）</option>`).join("")}</select>` : ""}
      <div class="spacer"></div><span class="muted num">${data.matches.length}試合</span></div>
    <div class="scroll day">${shown.map(([competition, matches]) => `
      <div class="panel ${segClass("", competition)}"><h3><button type="button" class="group-toggle" data-group="${esc(competition)}" aria-expanded="${closed.has(competition) ? "false" : "true"}">${esc(competition)}<small class="muted">${matches.length}試合</small></button></h3>
        ${closed.has(competition) ? "" : rounds(matches).map(([round, rows]) => `<h4 class="round">${esc(round)}</h4><div class="day-grid">${rows.map((m) => matchRow(m, { note: true })).join("")}</div>`).join("")}</div>`).join("") || '<div class="empty">この日の試合はありません。</div>'}</div>`;
  if (data.prev_date) $("d-prev").addEventListener("click", () => { state.matches.date = data.prev_date; renderPage(); });
  if (data.next_date) $("d-next").addEventListener("click", () => { state.matches.date = data.next_date; renderPage(); });
  const comp = $("d-comp");
  if (comp) comp.addEventListener("change", (e) => { state.matches.competition = e.target.value; renderPage(); });
  content.querySelectorAll("[data-group]").forEach((h) => h.addEventListener("click", () => {
    const name = h.dataset.group;
    const now = new Set(state.matches.closed || []);
    if (now.has(name)) now.delete(name); else now.add(name);
    state.matches.closed = [...now];
    renderMatches.focus = name;
    renderPage();
  }));
  // キーボードで開け閉めしたとき、描き直したあとも同じ見出しにフォーカスを戻す
  if (renderMatches.focus) {
    const again = [...content.querySelectorAll("[data-group]")].find((b) => b.dataset.group === renderMatches.focus);
    renderMatches.focus = "";
    if (again) again.focus();
  }
  bindMatchRows(content);
}

async function renderMatchDetail(content, detail) {
  const m = await call("match", detail.year, detail.competitionId, detail.matchId);
  if (!m) return;
  const hasDh = Object.values(m.lineups || {}).some((r) => r && r.designated_hitter_id);
  // 連合チームの選手は名簿上の学校（試合のチームは代表校）
  const link = (team, person) => playerLink((m.player_schools || {})[person.player_id] || team, person.player_id, person.name, m.school_year);
  // 経過の1行。文言は Python が対応表（config/screen/match_wording_v1.json）から作る
  const highlightRow = (h, attacking) => {
    const defending = h.school_id !== attacking;
    const who = h.player_name || (defending ? teamParts(h.school_name)[0] : "");
    const from = defending && h.player_name ? `<small class="muted">（${esc(teamParts(h.school_name)[0])}）</small>` : "";
    const cls = h.kind === "substitution" ? "sub" : h.score || h.kind === "score" ? `score${h.is_home_run ? " hr" : ""}` : "";
    return `<div class="ev ${cls}"><span class="who" title="${esc(who)}">${esc(who)}</span><span class="what">${esc(h.text)}${from}${h.kind === "substitution" && h.moment ? `<small class="muted">（${esc(h.moment)}）</small>` : ""}</span>${h.score ? `<span class="now">${esc(h.score)}</span>` : ""}</div>`;
  };
  // 成績の表（行・守備の印・計の行は Python が作る。match_tables.py）。0 は薄く
  const num = (v) => `<td class="${v ? "" : "zero"}">${v ?? 0}</td>`;
  const more = Boolean(state.matches.more);
  const BAT = [["at_bats", "打数"], ["runs", "得点"], ["hits", "安打"], ["rbi", "打点"], ["home_runs", "本塁打"], ["walks_hbp", "四死球"], ["strikeouts", "三振"]];
  const BAT_MORE = [["doubles", "二塁打"], ["triples", "三塁打"], ["sacrifice_bunts", "犠打"], ["stolen_bases", "盗塁"], ["caught_stealing", "盗塁死"], ["picked_off", "牽制死"], ["grounded_into_double_plays", "併殺打"], ["errors", "失策"], ["passed_balls", "捕逸"]];
  const PIT = [["pitches", "球数"], ["batters_faced", "打者"], ["hits_allowed", "安打"], ["home_runs_allowed", "被本塁打"], ["walks_hbp", "四死球"], ["strikeouts", "三振"], ["runs_allowed", "失点"], ["earned_runs", "自責"]];
  const PIT_MORE = [["wild_pitches", "暴投"], ["errors", "失策"]];
  const batting = (team) => {
    const table = ((m.stat_tables || {})[team] || {}).batting;
    if (!table) return "";
    const cols = more ? [...BAT, ...BAT_MORE] : BAT;
    return `<table class="stat-table batting-table full"><tr><th class="slot">打順</th><th class="name">打者</th><th class="pos">守備</th>${cols.map(([, label]) => `<th>${label}</th>`).join("")}</tr>
      ${table.rows.map((b) => `<tr class="${b.sub ? "sub" : ""}"><td class="slot">${b.slot || ""}</td><td class="name">${link(team, b)}</td><td class="pos">${esc(b.mark)}</td>${cols.map(([key]) => num(b[key])).join("")}</tr>`).join("")}
      <tr class="total"><td></td><td class="name">計</td><td></td>${cols.map(([key]) => num(table.total[key])).join("")}</tr></table>`;
  };
  const pitching = (team) => {
    const table = ((m.stat_tables || {})[team] || {}).pitching;
    if (!table) return "";
    const cols = more ? [...PIT, ...PIT_MORE] : PIT;
    return `<table class="stat-table pitching-table full"><tr><th class="name">投手</th><th>回</th>${cols.map(([, label]) => `<th>${label}</th>`).join("")}</tr>
      ${table.rows.map((p) => `<tr><td class="name">${link(team, p)}${p.mark ? `<small class="appearance">${esc(p.mark)}</small>` : ""}</td><td>${esc(p.innings)}</td>${cols.map(([key]) => key === "pitches"
        ? `<td class="${p.pitches ? "" : "zero"}">${p.pitches || 0}${p.fatigue ? `<small class="fatigue">${esc(p.fatigue)}</small>` : ""}</td>` : num(p[key])).join("")}</tr>`).join("")}
      <tr class="total"><td class="name">計</td><td>${esc(table.total.innings)}</td>${cols.map(([key]) => num(table.total[key])).join("")}</tr></table>`;
  };
  const teams = [[m.team1_id, m.team1_name], [m.team2_id, m.team2_name]];
  // 経過：1回を1行にし、表（先攻）を左・裏（後攻）を右に。得点の行の右にその時点の点数（先攻−後攻）。
  // 選手交代（代打・代走・守備固め・控えと交代）は「選手交代も出す」のときだけ
  const progress = () => {
    const rows = (m.highlights || []).filter((h) => h.kind !== "substitution" || state.matches.showSubs);
    if (!rows.length) return '<div class="panel muted">得点や盗塁などの動きはありませんでした。</div>';
    const board = m.board || [];
    const top = board.find((b) => b.batting_first) || board[0] || { school_id: m.team1_id, name: m.team1_name };
    const bottom = board.find((b) => b !== top) || { school_id: m.team2_id, name: m.team2_name };
    const cell = (inning, half) => rows.filter((h) => h.inning === inning && h.half === half)
      .map((h) => highlightRow(h, (half === "表" ? top : bottom).school_id)).join("");
    const innings = [...new Set(rows.map((h) => h.inning))].sort((a, b) => a - b);
    return `<table class="innings"><colgroup><col style="width:64px"><col><col></colgroup>
      <thead><tr><th></th><th>${teamHtml(top.name)}<small class="muted">　表の攻撃</small></th><th>${teamHtml(bottom.name)}<small class="muted">　裏の攻撃</small></th></tr></thead>
      <tbody>${innings.map((i) => `<tr><td class="inn">${i}回</td><td>${cell(i, "表")}</td><td>${cell(i, "裏")}</td></tr>`).join("")}</tbody></table>`;
  };
  // 交代：同じ回・同じ打席の前の交代を1つの枠に（Python の change_groups）
  const history = () => {
    if (!m.has_lineup_record) return '<div class="panel muted">配置記録なし</div>';
    const groups = m.change_groups || [];
    if (!groups.length) return '<div class="panel muted">この試合の交代・守備変更はありません。</div>';
    return `<div class="panel change-history">${groups.map((g) => `<div class="lineup-change">
      <div class="change-when"><b>${esc(g.moment)}</b></div>
      <div class="change-school">${esc(g.school_name)}</div>
      <div class="change-what">${g.changes.map((c) => `<div class="change-item"><span class="badge">${esc(c.badge || c.label)}</span>
        ${c.outgoing && c.incoming ? `<span>${link(c.school_id, c.outgoing)} → ${link(c.school_id, c.incoming)} <span class="muted">（${c.batting_order}番）</span></span>` : ""}
        ${c.moves.length ? `<div class="position-moves">${c.moves.map((p) => `<span>${link(c.school_id, p)} <span class="muted">${esc(p.before)} → ${esc(p.after)}</span></span>`).join("<span class='muted'>／</span>")}</div>` : ""}
        ${c.pitcher_change ? `<div class="dh-change-line">投手：${link(c.school_id, c.pitcher_change.outgoing)} → ${link(c.school_id, c.pitcher_change.incoming)}</div>` : ""}
        ${(c.batting_changes || []).map((b) => `<div class="dh-change-line">${b.batting_order}番：${link(c.school_id, b.outgoing)} → ${link(c.school_id, b.incoming)}</div>`).join("")}
        ${(c.roles_ended || []).map((p) => `<div class="dh-change-line">${link(c.school_id, p)}：${esc(p.role)}役終了</div>`).join("")}</div>`).join("")}
        ${(g.fully_exited || []).length ? `<div class="dh-change-line">完全退場：${g.fully_exited.map((p) => link(g.school_id, p)).join("、")}</div>` : ""}
      </div></div>`).join("")}</div>`;
  };
  const tabs = [["progress", "経過"], ["stats", "成績"], ["changes", "交代"]];
  content.innerHTML = `<div class="head"><button class="btn small" id="m-back">← 試合の一覧</button>
      <h2>${esc(m.competition_name)}　${esc(m.round_name || m.group_name)}</h2>
      <span class="muted">${fmtDate(m.match_date)}</span>
      <div class="spacer"></div>
      ${m.has_detail ? `<div class="tabs" role="tablist" aria-label="試合の記録">${tabs.map(([key, label]) => `<button class="tab" type="button" id="m-tab-${key}" role="tab" data-match-tab="${key}" aria-controls="m-tab-body">${label}</button>`).join("")}</div>` : ""}
      <button class="btn small" id="m-bracket">トーナメント表で見る</button></div>
    ${scoreboard(m, true)}
    <div class="scroll match-detail">
      ${m.has_detail ? '<div id="m-tab-body" role="tabpanel"></div>'
        : `<p class="muted">${m.status === "completed" ? "この試合の詳しい記録はありません。" : "まだ試合をしていません。"}</p>`}
    </div>`;
  $("m-back").addEventListener("click", () => { state.matches.detail = null; renderPage(); });
  $("m-bracket").addEventListener("click", () => openBracketAt(m.school_year, m.competition_id, m.match_id));
  content.querySelectorAll(".link[data-school]").forEach((a) => a.addEventListener("click", () => openSchool(a.dataset.school)));
  if (!m.has_detail) return;
  const renderTab = (key) => {
    // 前のタブの名前（先発打順・守備配置）は「成績」に読み替える
    if (key === "lineups") key = "stats";
    if (!tabs.some(([value]) => value === key)) key = "progress";
    state.matches.tab = key;
    content.querySelectorAll("[data-match-tab]").forEach((button) => {
      const selected = button.dataset.matchTab === key;
      button.classList.toggle("on", selected);
      button.setAttribute("aria-selected", String(selected));
    });
    const body = $("m-tab-body");
    body.setAttribute("aria-labelledby", `m-tab-${key}`);
    if (key === "progress") {
      body.innerHTML = `<div class="stats-bar"><p class="muted">得点・盗塁・継投などの動きです。</p>
        <label class="toggle"><input type="checkbox" id="m-subs" ${state.matches.showSubs ? "checked" : ""}>選手交代も出す</label></div>
        ${progress()}`;
      $("m-subs").addEventListener("change", (e) => { state.matches.showSubs = e.target.checked; renderTab("progress"); });
    }
    else if (key === "changes") body.innerHTML = history();
    else {
      body.innerHTML = `<div class="stats-bar"><p class="muted">${m.has_lineup_record
        ? `守備は守った順。打＝代打、走＝代走、守＝守備から出場${hasDh ? "、DH＝指名打者" : ""}。交代した選手は元の選手の下に並べます。`
        : "配置記録なし：この試合の打順・実守備位置は不明です。"}</p>
        <button class="btn small" type="button" id="m-more">${more ? "基本の列だけにする" : "すべての列を出す"}</button></div>
        <div class="box${more ? " wide" : ""}">${teams.map(([team, name]) => `<div class="panel"><h3>${teamHtml(name)}</h3>${batting(team)}<div class="stat-gap"></div>${pitching(team)}</div>`).join("")}</div>`;
      $("m-more").addEventListener("click", () => { state.matches.more = !more; renderPage(); });
    }
    bindPlayerLinks(body);
    refreshLocation();
  };
  content.querySelectorAll("[data-match-tab]").forEach((button) => button.addEventListener("click", () => renderTab(button.dataset.matchTab)));
  bindPlayerLinks(content.querySelector(".board.hero"));
  renderTab(state.matches.tab || "progress");
}

// ---- 学校：一覧（見えている行だけ描く） → 詳細（タブ） ----

const SCHOOL_COLS = [
  ["pref", "都道府県"], ["name", "校名"], ["ownership", "設置者"],
  ["members", "部員", 1, "今の部員の数（引退した3年生を除く）"],
  ["overall", "総合", 1], ["batting", "打撃", 1], ["pitching", "投手", 1],
  ["defense", "守備", 1], ["running", "走力", 1], ["reputation", "評判", 1],
  ["koshien_summer", "夏", 1, "甲子園の出場回数（夏。実際の記録＋ゲーム内の記録）"],
  ["koshien_spring", "春", 1, "甲子園の出場回数（春。実際の記録＋ゲーム内の記録）"],
  ["record", "勝敗", 1], ["rate", "勝率", 1],
  ["best", "今年度の最高成績"],
];

// 学校能力のランク（S〜G）。数値は内部で持ち、境目は config/screen/screen_v1.json
function rankOf(value) {
  for (const [rank, min] of state.ranks || []) if (value >= min) return rank;
  return "G";
}

function rankHtml(value) {
  if (value === undefined || value === null) return "…";
  const rank = rankOf(value);
  return `<span class="rank r-${rank}">${rank}</span>`;
}

// 能力をバーやレーダーに描くときの幅（0〜1）。ランクの境目の広さに合わせる
function abilityScale(value) {
  const mins = (state.ranks || []).map(([, min]) => min);
  const top = mins.length ? mins[0] + 4 : 70, bottom = mins.length ? mins[mins.length - 1] - 6 : 40;
  return Math.max(0, Math.min(1, (value - bottom) / (top - bottom)));
}

function winRate(s) {
  const games = s.wins + s.losses;
  return games ? (s.wins / games).toFixed(3).replace(/^0/, "") : "−";
}
const RESULT_FILTERS = [
  ["", "成績すべて"], ["3000", "甲子園出場"], ["2000", "地区大会出場以上"], ["1012", "都道府県ベスト8以上"],
];
const RH = 32;

function openSchool(schoolId) {
  state.schools.detail = schoolId;
  state.schools.player = null;
  state.schools.coach = null;
  state.schools.tab = "overview";
  state.page = "schools";
  renderMenu();
  renderPage();
}

async function renderSchools(content) {
  const st = state.schools;
  if (st.coach) return renderCoach(content, st.coach);
  if (st.player) return renderPlayer(content, st.player);
  if (st.detail) return renderSchoolDetail(content, st.detail);
  const data = await call("schools");
  if (!data) return;
  st.data = data;
  const prefs = [...new Map(data.schools.map((s) => [s.prefecture_code, s.prefecture])).entries()].sort();
  const owners = [...new Set(data.schools.map((s) => s.ownership))];
  const f = st.filter;
  const opt = (value, label, current) => `<option value="${esc(value)}" ${value === current ? "selected" : ""}>${esc(label)}</option>`;
  content.innerHTML = `<div class="head"><h2>学校</h2>
      <select id="s-pref">${opt("", "全国", f.pref)}${prefs.map(([c, n]) => opt(c, n, f.pref)).join("")}</select>
      <button class="btn small" type="button" id="s-map">地図から選ぶ</button>
      <select id="s-owner">${opt("", "設置者すべて", f.owner)}${owners.map((o) => opt(o, o, f.owner)).join("")}</select>
      <select id="s-result">${RESULT_FILTERS.map(([v, l]) => opt(v, l, f.result)).join("")}</select>
      <input type="search" id="s-name" placeholder="校名で探す" value="${esc(f.name)}">
      ${data.abilities_status === "computing" ? '<span class="muted">能力を計算しています…</span>' : ""}
      <div class="spacer"></div><span class="muted num" id="s-count"></span></div>
    <div class="body">
      <div class="grid"><div class="ghead" id="s-head"></div><div class="gscroll" id="s-scroll"><div id="s-space"></div></div></div>
      <aside class="side school-side" id="s-side"><div class="empty">学校を選ぶと、能力と今年度の成績が出ます。</div></aside>
    </div>`;
  for (const [id, key] of [["s-pref", "pref"], ["s-owner", "owner"], ["s-result", "result"]]) {
    $(id).addEventListener("change", (e) => { f[key] = e.target.value; applySchoolFilter(); });
  }
  $("s-name").addEventListener("input", (e) => { f.name = e.target.value.trim(); applySchoolFilter(); });
  $("s-map").addEventListener("click", async () => {
    const picked = await pickFromMap({ title: "地図から都道府県を選ぶ", prefecture: f.pref,
      prefectures: new Set(prefs.map(([c]) => c)) });
    if (!picked) return;
    f.pref = picked.prefecture;
    $("s-pref").value = f.pref;
    applySchoolFilter();
  });
  $("s-scroll").addEventListener("scroll", () => requestAnimationFrame(renderSchoolRows));
  applySchoolFilter();
  if (st.selected) showSchoolSide(st.selected);
  if (data.abilities_status === "computing") {
    clearTimeout(renderSchools.retry);
    renderSchools.retry = setTimeout(() => {
      if (state.page === "schools" && !st.detail && !state.busy) renderPage();
    }, 4000);
  }
}

function schoolValue(s, key) {
  if (key === "pref") return s.prefecture_code + s.name;
  if (key === "record") return s.wins - s.losses / 100;
  if (key === "rate") return s.wins + s.losses ? s.wins / (s.wins + s.losses) + (s.wins + s.losses) / 1e6 : -1;
  if (key === "best") return s.best_score;
  // 評判：高いランクほど大きい数（ランクの並びは高い順）
  if (key === "reputation") { const i = state.schools.data.reputation_ranks.indexOf(s.reputation); return i < 0 ? -1 : -i; }
  if (["overall", "batting", "pitching", "defense", "running"].includes(key)) return s.abilities ? s.abilities[key] : -1;
  return s[key] ?? "";
}

function applySchoolFilter() {
  const st = state.schools, f = st.filter;
  st.view = st.data.schools.filter((s) =>
    (!f.pref || s.prefecture_code === f.pref) && (!f.owner || s.ownership === f.owner)
    && (!f.result || s.best_score >= Number(f.result))
    && (!f.name || s.name.includes(f.name) || s.official_name.includes(f.name)));
  st.view.sort((a, b) => {
    const x = schoolValue(a, st.sortKey), y = schoolValue(b, st.sortKey);
    return (x < y ? -1 : x > y ? 1 : 0) * st.sortDir;
  });
  $("s-count").textContent = `${st.view.length.toLocaleString()}校`;
  $("s-head").innerHTML = SCHOOL_COLS.map(([key, label, num, title]) =>
    `<div data-k="${key}"${title ? ` title="${esc(title)}"` : ""} class="${num ? "n" : ""} ${key === st.sortKey ? "sorted" : ""}" data-dir="${st.sortDir > 0 ? "▲" : "▼"}">${label}</div>`).join("");
  $("s-head").querySelectorAll("div").forEach((d) => d.addEventListener("click", () => {
    const key = d.dataset.k, numeric = (SCHOOL_COLS.find((c) => c[0] === key) || [])[2] || key === "best";
    st.sortDir = st.sortKey === key ? -st.sortDir : (numeric ? -1 : 1);
    st.sortKey = key;
    applySchoolFilter();
  }));
  $("s-scroll").scrollTop = 0;
  renderSchoolRows();
}

function renderSchoolRows() {
  const st = state.schools, scroll = $("s-scroll"), space = $("s-space");
  if (!scroll) return;
  space.style.height = `${st.view.length * RH}px`;
  const first = Math.max(0, Math.floor(scroll.scrollTop / RH) - 5);
  const last = Math.min(st.view.length, first + Math.ceil(scroll.clientHeight / RH) + 10);
  let html = "";
  for (let i = first; i < last; i++) {
    const s = st.view[i], a = s.abilities;
    const ab = (key) => a ? rankHtml(a[key]) : "…";
    html += `<div class="grow ${s.school_id === st.selected ? "sel" : ""}" style="top:${i * RH}px" data-id="${esc(s.school_id)}">
      <div class="pf">${esc(s.prefecture)}</div><div class="nm" title="${esc(s.official_name)}">${esc(s.name)}</div><div class="ow">${esc(s.ownership)}</div>
      <div class="n">${s.members ?? "−"}</div>
      <div class="n">${ab("overall")}</div><div class="n">${ab("batting")}</div><div class="n">${ab("pitching")}</div>
      <div class="n">${ab("defense")}</div><div class="n">${ab("running")}</div>
      <div class="n">${s.reputation ? `<span class="rank r-${s.reputation}">${s.reputation}</span>` : "−"}</div>
      <div class="n${s.koshien_summer ? "" : " zero"}">${s.koshien_summer || "−"}</div><div class="n${s.koshien_spring ? "" : " zero"}">${s.koshien_spring || "−"}</div>
      <div class="n">${s.wins}-${s.losses}</div>
      <div class="n">${winRate(s)}</div>
      <div class="best ${s.best_score >= 3000 ? "national" : s.best_score >= 2000 ? "regional" : ""}" title="${esc(s.best)}">${esc(s.best)}</div></div>`;
  }
  space.innerHTML = html;
  space.querySelectorAll(".grow").forEach((r) => r.addEventListener("click", () => {
    st.selected = r.dataset.id;
    renderSchoolRows();
    showSchoolSide(r.dataset.id);
  }));
}

async function showSchoolSide(schoolId) {
  const d = await call("school_side", schoolId);
  const side = $("s-side");
  if (!d || !side || state.schools.selected !== schoolId) return;
  drawSchoolSide(side, d, { noAbilities: "能力は計算が終わると出ます", noResults: "今年度の試合はまだありません" });
}

const SCHOOL_TABS = [["overview", "概要"], ["yearly", "年度別成績"], ["koshien", "甲子園"], ["members", "部員"], ["games", "試合一覧"], ["coaches", "歴代監督"]];
const ABILITY_LABELS = [
  ["overall", "総合"], ["batting", "打撃"], ["contact", "ミート"], ["power", "長打"], ["discipline", "選球"],
  ["pitching", "投手"], ["ace", "エース"], ["pitching_depth", "投手層"], ["bullpen", "救援"],
  ["defense", "守備"], ["running", "走力"],
];
const HANDS = { R: "右", L: "左", S: "両" };

async function renderSchoolDetail(content, schoolId) {
  const st = state.schools;
  const d = await call("school", schoolId);
  if (!d) return;
  content.innerHTML = `<div class="profile ${segClass("", "")}"><div class="profile-top"><button class="btn small" id="sd-back">← 学校の一覧</button>
      <h2>${esc(d.name)}</h2>
      <div class="facts"><span>${esc(d.prefecture)}・${esc(d.ownership)}</span>${d.official_name !== d.name ? `<span>${esc(d.official_name)}</span>` : ""}
        ${d.coach ? `<span>監督 <button class="link" data-coach="${esc(d.coach.coach_id)}">${esc(d.coach.display_name)}</button>（${d.coach.age}歳・在任${d.coach.tenure_years}年目）</span>` : ""}</div>
      <div class="spacer"></div>
      <div class="marks">${d.abilities ? `<span>総合${rankHtml(d.abilities.overall)}</span>` : ""}${d.reputation_rank ? `<span>評判<span class="rank r-${d.reputation_rank}">${d.reputation_rank}</span></span>` : ""}</div>
      <button class="btn small ghost" id="sd-ai" title="AI（ChatGPT・Claudeなど）に読ませる形で、この学校の全年度の試合・個人成績・戦力・監督などをフォルダに書き出します">AI分析用に出力</button>
      <button class="btn small" id="sd-edit">編集…</button></div>
    <div class="tabs">${SCHOOL_TABS.filter(([k]) => k !== "coaches" || d.coach).map(([k, l]) => `<button class="tab dtab ${st.tab === k ? "on" : ""}" data-k="${k}">${l}</button>`).join("")}</div></div>
    <div class="scroll" id="sd-body"></div>`;
  bindCoachLinks(content);
  $("sd-back").addEventListener("click", () => { st.detail = null; renderPage(); });
  $("sd-edit").addEventListener("click", () => editSchool(d));
  $("sd-ai").addEventListener("click", () => exportAi("school", { school_id: schoolId }));
  content.querySelectorAll(".dtab").forEach((b) => b.addEventListener("click", () => { st.tab = b.dataset.k; renderPage(); }));
  const body = $("sd-body");
  if (st.tab === "overview") await drawOverview(body, d);
  if (st.tab === "yearly") body.innerHTML = schoolYearly(d);
  if (st.tab === "koshien") {
    body.innerHTML = schoolKoshien(d);
    // 出場した年を押すと、その大会のトーナメント表へ
    body.querySelectorAll("[data-koshien-cid]").forEach((a) => a.addEventListener("click", () =>
      openCompetition(Number(a.dataset.koshienYear), a.dataset.koshienCid)));
  }
  if (st.tab === "members") drawMembers(body, d);
  if (st.tab === "games") await schoolGames(body, d);
  if (st.tab === "coaches") await schoolCoaches(body, schoolId);
}

function bindCoachLinks(root) {
  root.querySelectorAll("[data-coach]").forEach((el) => el.addEventListener("click", () => openCoach(el.dataset.coach)));
}

function openCoach(coachId) {
  const st = state.schools;
  st.coach = { id: coachId, school: st.detail, tab: st.tab };
  st.player = null;
  state.page = "schools";
  renderMenu();
  renderPage();
}

function tenureNote(d) {
  return `<p class="muted note">「開始時の設定」はゲーム開始（${fmtDate(d.simulation_start, { year: true })}）より前の在任で、実際に進めた記録ではありません。</p>`;
}

function tenureRows(rows, person) {
  return rows.map((p) => `<tr>
    <td>${person ? `<button class="link" data-coach="${esc(p.coach_id)}">${esc(p.name)}</button>`
      : `<button class="link" data-coach-school="${esc(p.school_id)}">${esc(p.school_name)}</button>`}
      ${person ? `<div class="muted">${esc(p.school_name)}（${esc(p.name_basis)}の校名）</div>` : ""}
      ${p.school_name !== p.current_school_name ? `<div class="muted">現在：${esc(p.current_school_name)}</div>` : ""}</td>
    <td class="num">${fmtDate(p.start_date, { year: true })}${p.configured_past ? '<div class="muted">開始時の設定</div>' : ""}</td>
    <td class="num">${p.last_day ? fmtDate(p.last_day, { year: true }) : "現在"}</td>
    <td class="num">${p.end_date ? fmtDate(p.end_date, { year: true }) : "−"}</td>
    <td>${p.tenure_years}${p.end_date ? "年" : "年目"}</td><td>${esc(p.status)}</td></tr>`).join("");
}

function tenureTable(rows, person) {
  return `<table class="list"><tr><th>${person ? "監督" : "所属校"}</th><th>就任日</th><th>在任最終日</th><th title="異動・退任が有効になる日。在任はその前日まで">離任日</th><th>在任</th><th>区分</th></tr>${tenureRows(rows, person)}</table>`;
}

// 歴代監督のタブ（見出しとタブはほかのタブと同じ。renderSchoolDetail から呼ぶ）
async function schoolCoaches(body, schoolId) {
  const d = await call("school_coaches", schoolId);
  if (!d || state.page !== "schools" || state.schools.detail !== schoolId ||
      state.schools.tab !== "coaches" || state.schools.coach) return;
  body.innerHTML = `<div class="panel"><h3>歴代監督</h3>${tenureTable(d.coaches, true)}${tenureNote(d)}</div>`;
  bindCoachLinks(body);
}

async function renderCoach(content, target) {
  const d = await call("coach", target.id);
  if (!d || state.page !== "schools" || state.schools.coach !== target) return;
  const current = d.current_school;
  const record = d.official_record;
  const lean = (v) => v >= 50 ? `left:50%;width:${(v - 50)}%` : `left:${v}%;width:${50 - v}%`;
  content.innerHTML = `<div class="profile flat"><div class="profile-top"><button class="btn small" id="c-back">← 学校へ戻る</button><h2>${esc(d.name)}</h2>
      <div class="facts"><span>${esc(d.status)}の監督</span><span title="年齢と在任年目は年度で数えます">${d.age}歳（${d.birth_year}年生まれ）</span>
        <span>${current ? `<button class="link" data-coach-school="${esc(current.school_id)}">${esc(current.name)}</button>　${d.appointment_year}年就任・在任${d.tenure_years}年目` : "現在の所属なし"}</span>
        ${d.retired_on ? `<span>退任日 ${fmtDate(d.retired_on, { year: true })}</span>` : ""}</div><div class="spacer"></div>
      <div class="marks"><span title="${fmtDate(record.from_date, { year: true })}以降の試合を、試合日の所属で数えます（不戦勝・不戦敗は除く）">指揮した公式戦 <b class="num">${record.wins}勝${record.losses}敗</b></span></div></div></div>
    <div class="scroll">
      <div class="panel"><h3>能力・采配傾向<small class="muted">1〜100。中央の線が50</small></h3>${d.abilities.map((a) => `<div class="lean"><span>${esc(a.label)}</span>
        <div class="track50"><i style="${lean(a.value)}"></i></div><span class="v">${a.value}</span><span class="d">${esc(a.description)}</span></div>`).join("")}</div>
      ${coachTournamentView(d.tournament_record, d.simulation_start)}
      <div class="panel"><h3>在任・異動履歴</h3>${tenureTable(d.periods, false)}${tenureNote(d)}</div></div>`;
  $("c-back").addEventListener("click", () => {
    state.schools.coach = null;
    state.schools.detail = target.school;
    state.schools.tab = target.tab;
    renderPage();
  });
  content.querySelectorAll("[data-coach-school]").forEach((a) => a.addEventListener("click", () => openSchool(a.dataset.coachSchool)));
  content.querySelectorAll("[data-coach-cid]").forEach((a) => a.addEventListener("click", () => {
    state.competitions.view = { year: Number(a.dataset.coachYear), id: a.dataset.coachCid };
    state.page = "competitions";
    renderMenu();
    renderPage();
  }));
}

function coachTournamentView(data, start) {
  const link = (r, text) => `<button class="link" data-coach-cid="${esc(r.competition_id)}" data-coach-year="${r.school_year}">${esc(text)}</button>`;
  const school = (r) => `${esc(r.school_name)}${r.school_name !== r.current_school_name ? `<div class="muted">現在：${esc(r.current_school_name)}</div>` : ""}`;
  return `<div class="panel"><h3>大会実績</h3><table class="list">
    <tr><th>大会区分</th><th class="n" title="本大会の最初の試合を指揮した回数。全国大会だけ数え、ほかは「−」">出場回数</th><th class="n" title="決勝を指揮して優勝した回数。途中で交代すると「出場0回・優勝1回」もあります">優勝回数</th><th>最高成績</th></tr>
    ${data.summary.map((r) => `<tr><td>${esc(r.label)}</td><td class="n" ${r.appearances === null ? 'title="全国大会以外は出場回数を数えません"' : ""}>${r.appearances ?? "−"}</td><td class="n">${r.championships}</td><td>${esc(r.best_finish || "−")}</td></tr>`).join("")}</table>
    <p class="muted note">同じ大会は1回まで。${fmtDate(start, { year: true })}より前と、不戦で決まった成績は数えません。</p>
    ${data.records.length ? "" : '<p class="muted">確認できる大会実績はまだありません。</p>'}
    <table class="list"${data.records.length ? "" : " hidden"}><tr><th>大会年度</th><th>大会</th><th>学校</th><th>本人の記録</th><th>出場の確認日</th><th>成績の決定日</th></tr>
    ${data.records.map((r) => `<tr><td>${link(r, `${r.school_year}年度`)}</td><td>${link(r, r.competition_name)}</td><td>${school(r)}</td>
      <td>${link(r, [r.appearance ? "出場" : "", r.personal_finish || ""].filter(Boolean).join("・"))}</td>
      <td>${r.appearance ? fmtDate(r.first_game_date, { year: true }) : "−"}</td><td>${r.personal_finish ? fmtDate(r.decision_date, { year: true }) : "−"}</td></tr>`).join("")}</table>
    </div>
    <details class="panel coach-references"><summary>所属校に関係する参考記録（本人の実績には加算しない）</summary>
    <p class="muted note">在任中に開かれた大会での、所属校の公式の成績です。</p>
    <table class="list"><tr><th>大会年度</th><th>大会</th><th>学校</th><th>区分</th><th>決着</th><th>学校の最終成績</th></tr>
    ${data.references.map((r) => `<tr><td>${link(r, `${r.school_year}年度`)}</td><td>${link(r, r.competition_name)}</td><td>${school(r)}</td>
      <td>${esc(r.label)}</td><td>${esc(r.resolution)}</td><td>${link(r, r.finish)}</td></tr>`).join("")}</table>
    ${data.references.length ? "" : '<p class="muted">該当する参考記録はありません。</p>'}</details>`;
}

// 学校の編集（そのセーブの中だけ。実際の校名変更・実状に合わせる）
const INFO_LABELS = { display_name: "表示名", short_name: "短い名前", ownership_type: "設置者" };

async function editSchool(d) {
  const e = d.edit;
  const rep = e.reputation;
  const owner = (v) => (e.ownership_options.find((o) => o.value === v) || {}).label || v;
  const history = e.history.map((h) => `<tr><td>${esc(h.date)}</td><td>${Object.entries(h.changes).map(([k, v]) => `${INFO_LABELS[k]}：${esc(k === "ownership_type" ? owner(v) : v)}`).join("、")}</td></tr>`).join("");
  const teamHistory = e.team_history.map((h) => `<tr><td>${esc(h.date)}</td><td>総合力 ${h.before.toFixed(1)} → ${h.achieved.toFixed(1)}（指定 ${h.requested.toFixed(1)}）</td></tr>`).join("");
  const body = `<p>変更はこのセーブに保存します。</p>
    <label class="field">編集する項目<select id="ed-operation" class="ask-input">
      <option value="info">学校の情報</option>${e.team_editable ? '<option value="team">現在のチームの強さ</option>' : ""}
      ${rep ? '<option value="reputation">学校の評判</option>' : ""}</select></label>
    <fieldset id="ed-info"><legend>学校の情報</legend>
      <label class="field">表示名<input class="ask-input" id="ed-display" required type="text" maxlength="60" value="${esc(e.display_name)}"></label>
      <label class="field">短い名前<input class="ask-input" id="ed-short" required type="text" maxlength="20" value="${esc(e.short_name)}"></label>
      <label class="field">設置者<select class="ask-input" id="ed-owner">${e.ownership_options.map((o) => `<option value="${esc(o.value)}" ${o.value === e.ownership_type ? "selected" : ""}>${esc(o.label)}</option>`).join("")}</select></label>
      <p>変更日より前の試合は当時の名前で表示します。</p>
      ${history ? `<table class="list">${history}</table>` : ""}</fieldset>
    ${e.team_editable ? `<fieldset id="ed-team" hidden disabled><legend>現在のチームの強さ</legend>
      <p>現在の総合力：${d.abilities ? d.abilities.overall.toFixed(1) : "−"}。現在の部員の能力を調整します。新入生への一律補正はありません。</p>
      <label class="field">指定方法<select id="ed-team-kind"><option value="number">数値</option><option value="rank">ランク</option></select></label>
      <input class="ask-input" id="ed-target" type="number" min="1" max="100" step="0.1" required value="${d.abilities?.overall || 50}">
      <select class="ask-input" id="ed-rank" hidden>${e.team_ranks.map((r) => `<option>${r}</option>`).join("")}</select>
      <button class="btn small" type="button" id="ed-preview">変更結果を確認</button><p id="ed-preview-result" role="status"></p>
      ${teamHistory ? `<table class="list">${teamHistory}</table>` : ""}</fieldset>` : ""}
    ${rep ? `<fieldset id="ed-reputation" hidden disabled><legend>学校の評判</legend>
      <p>現在値：${rep.current.toFixed(3)}（ランク ${esc(rep.rank)}）。${rep.setting ? `指定値：${rep.setting.requested}／${rep.setting.mode === "fixed" ? "固定" : "自動変動"}（${esc(rep.setting.date)}）` : "指定はありません。"}</p>
      <label class="field">評判値（${rep.minimum}〜${rep.maximum}。大きいほど高評価）<input class="ask-input" id="ed-rep-value" type="number" min="${rep.minimum}" max="${rep.maximum}" step="any" required value="${rep.current}"></label>
      <label class="field">年度更新<select class="ask-input" id="ed-rep-mode"><option value="automatic" ${rep.setting?.mode !== "fixed" ? "selected" : ""}>成績に応じて自動変動</option><option value="fixed" ${rep.setting?.mode === "fixed" ? "selected" : ""}>指定した評判値を固定</option></select></label>
      <p>今いる選手の能力は変えず、翌4月以降の新入生に反映します。固定中も他校の変動で全国順位・ランクは変わります。</p></fieldset>` : ""}`;
  const teamTarget = () => $("ed-team-kind").value === "rank" ? $("ed-rank").value : $("ed-target").valueAsNumber;
  const updated = await ask({ title: `「${d.name}」を編集する`, body, ok: "保存する",
    mount: () => {
      $("ed-operation").addEventListener("change", () => {
        for (const key of ["info", "team", "reputation"]) {
          const field = $(`ed-${key}`);
          if (field) { field.hidden = key !== $("ed-operation").value; field.disabled = field.hidden; }
        }
      });
      if (e.team_editable) {
        $("ed-team-kind").addEventListener("change", () => {
          const numeric = $("ed-team-kind").value === "number";
          $("ed-target").hidden = $("ed-target").disabled = !numeric;
          $("ed-rank").hidden = $("ed-rank").disabled = numeric;
          $("ed-preview-result").textContent = "";
        });
        $("ed-preview").addEventListener("click", async () => {
          if (!$("ed-target").disabled && !$("ed-target").reportValidity()) return;
          const button = $("ed-preview"); const output = $("ed-preview-result"); button.disabled = true;
          try {
            const r = await api().preview_team(d.school_id, teamTarget());
            output.textContent = r.error || (r.reached ? `総合力 ${r.before.toFixed(1)} → ${r.achieved.toFixed(1)}。保存すると反映します。` : r.reason);
          } catch (error) { output.textContent = String(error); }
          finally { button.disabled = false; }
        });
      }
    },
    submit: async () => {
      const operation = $("ed-operation").value;
      const payload = operation === "info" ? {
        operation, display_name: $("ed-display").value.trim(), short_name: $("ed-short").value.trim(), ownership_type: $("ed-owner").value,
      } : operation === "team" ? { operation, target: teamTarget() } : {
        operation, value: $("ed-rep-value").valueAsNumber, mode: $("ed-rep-mode").value,
      };
      return api().edit_school(d.school_id, payload);
    },
  });
  if (!updated) return;
  state.schools.data = null;
  showToast(updated.result ? `総合力を ${updated.result.achieved.toFixed(1)} に変更しました` : "保存しました");
  renderPage();
}

// 連合チームで出た大会の印「連合（相手の学校）」
function unionNote(r) {
  if (!r.union || !r.union.length) return "";
  return ` <small class="union">連合（${r.union.map((u) => esc(u.name)).join("・")}）</small>`;
}

// 能力の1行：名前・棒・ランク・値。棒の幅は学校はランクの境目（abilityScale）、選手・監督は1〜100
function abilityLine(label, rank, width, value, lead = false) {
  return `<div class="abil${rank ? ` r-${rank}` : ""}${lead ? " lead" : ""}"><span>${esc(label)}</span><div class="meter"><i style="width:${Math.round(width * 100)}%"></i></div>${
    rank ? `<span class="rank r-${rank}">${rank}</span><span class="v">${value}</span>` : `<span class="v wide">${value}</span>`}</div>`;
}

// 概要：左に能力、中央に今年度の戦いぶり（大会ごとの勝ち上がり）、右に甲子園と主力の選手
async function drawOverview(body, d) {
  const side = await call("school_side", d.school_id);
  if (!side) return;
  const a = d.abilities;
  const seg = Object.fromEntries(d.this_year.map((r) => [r.competition_name, r]));
  const road = side.results.map((r) => {
    const info = seg[r.competition_name] || {};
    return `<div class="road ${segClass(info.segment, r.competition_name)}"><div><b>${esc(r.competition_name)}</b>${unionNote(r)}${finishBadge(r.finish)}<span class="muted num">${r.wins}勝${r.losses}敗</span></div>
      <div class="road-games">${r.games.map((g) => `<button type="button" class="${g.won ? "won" : "lost"}" data-cid="${esc(g.competition_id)}" data-mid="${esc(g.match_id)}" title="${esc(`${g.round_name} ${g.opponent_name}`)}">
        <small>${esc(g.round_name)}</small><span><b>${esc(g.opponent_name)}</b><i>${g.score === null ? (g.won ? "○" : "●") : `${g.score}-${g.opponent_score}`}</i></span></button>`).join("")}</div></div>`;
  }).join("");
  const koshien = [["夏", "summer"], ["春", "spring"]].map(([label, key]) => {
    const t = d.koshien[key].total;
    return `<b>${label} ${t.appearances}回</b><small>${t.appearances ? `${t.wins}勝${t.losses}敗・最高${esc(t.best || "—")}${t.championships ? `（優勝${t.championships}回）` : ""}<br>最近の出場は${t.last_year}年` : "出場なし"}</small>`;
  }).join("");
  // 主力：打席の多い打者・投球回の多い投手（今年度の公式戦）
  const top = (key, n) => d.members.filter((m) => m.stats[key]).sort((x, y) => y.stats[key] - x.stats[key]).slice(0, n);
  const pitchers = top("outs", 3), batters = top("plate_appearances", 9).sort((x, y) => (y.stats.average ?? 0) - (x.stats.average ?? 0)).slice(0, 5);
  const star = (m, value) => `<tr><td>${playerLink(d.school_id, m.player_id, m.name)}</td><td class="muted">${m.grade}年・${esc(m.position)}</td>${value}</tr>`;
  const stars = (pitchers.length || batters.length) ? `<div class="panel"><h3>主力の選手<small class="muted">今年度の公式戦</small></h3><table class="list stars">
      ${pitchers.map((m) => star(m, `<td class="n">防御率 ${m.stats.era === null ? "−" : m.stats.era.toFixed(2)}</td><td class="n muted">${fmtInnings(m.stats.outs)}回</td>`)).join("")}
      ${batters.map((m) => star(m, `<td class="n">打率 ${fmtAvg(m.stats.average)}</td><td class="n muted">${m.stats.home_runs ? `${m.stats.home_runs}本` : ""}</td>`)).join("")}</table></div>` : "";
  body.innerHTML = `<div class="trio">
    <div class="panel"><h3>能力<small class="muted">今の部員から</small></h3>${a ? `<div class="radar-row">${abilityRadar(a)}
      <div class="overall-rank"><span>総合</span>${rankHtml(a.overall)}</div></div>
      ${ABILITY_LABELS.filter(([k]) => k !== "overall").map(([k, l]) => abilityLine(l, rankOf(a[k]), abilityScale(a[k]), Math.round(a[k]), ["batting", "pitching", "defense", "running"].includes(k))).join("")}`
      : '<p class="muted">能力は選手で試合をしているときに出ます。</p>'}</div>
    <div class="panel"><h3>${d.school_year}年度の戦いぶり</h3>${road || '<p class="muted">まだ試合をしていません。</p>'}</div>
    <div><div class="panel"><h3>甲子園<small class="muted">実際の記録＋ゲーム</small></h3><div class="koshien-lines">${koshien}</div></div>${stars}</div>
  </div>`;
  body.querySelectorAll(".road-games button").forEach((b) => b.addEventListener("click", () => openMatch(side.school_year, b.dataset.cid, b.dataset.mid)));
  bindPlayerLinks(body);
}

// 能力のレーダーチャート（ミート・長打・走力・守備・エース・投手層）。総合は横に大きく出す
const RADAR_AXES = [["contact", "ミート"], ["power", "長打"], ["running", "走力"], ["defense", "守備"], ["ace", "エース"], ["pitching_depth", "投手層"]];

function abilityRadar(a) {
  const size = 250, center = size / 2, radius = 88;
  const point = (i, r) => {
    const angle = -Math.PI / 2 + (i * 2 * Math.PI) / RADAR_AXES.length;
    return [center + Math.cos(angle) * r, center + Math.sin(angle) * r];
  };
  const ring = (r) => RADAR_AXES.map((_, i) => point(i, r).join(",")).join(" ");
  const rings = [0.25, 0.5, 0.75, 1].map((f) => `<polygon points="${ring(radius * f)}" class="ring"/>`).join("");
  const spokes = RADAR_AXES.map((_, i) => `<line x1="${center}" y1="${center}" x2="${point(i, radius)[0]}" y2="${point(i, radius)[1]}" class="ring"/>`).join("");
  const shape = RADAR_AXES.map(([k], i) => point(i, radius * abilityScale(a[k])).join(",")).join(" ");
  const labels = RADAR_AXES.map(([k, l], i) => {
    const [x, y] = point(i, radius + 22);
    return `<text x="${x}" y="${y}" text-anchor="middle" dominant-baseline="middle">${l} <tspan class="r-${rankOf(a[k])}">${rankOf(a[k])}</tspan></text>`;
  }).join("");
  return `<svg class="radar" viewBox="0 0 ${size} ${size}" width="${size}" height="${size}">${rings}${spokes}<polygon points="${shape}" class="shape"/>${labels}</svg>`;
}

function schoolYearly(d) {
  const cell = (part) => part.best ? `${esc(part.best)}<span class="muted num">　${part.wins}-${part.losses}</span>` : '<span class="muted">−</span>';
  return `<div class="panel"><table class="list"><tr><th>年度</th><th>春</th><th>夏</th><th>秋</th><th class="n">勝敗</th></tr>
    ${d.yearly.map((y) => `<tr><td class="num">${y.school_year}年度</td><td>${cell(y.spring)}</td><td>${cell(y.summer)}</td><td>${cell(y.autumn)}</td><td class="n">${y.wins}-${y.losses}</td></tr>`).join("")}
  </table></div>`;
}

// 甲子園：合計（実際＋ゲーム内）と内訳。実際の記録がない学校はゲーム内だけ
function schoolKoshien(d) {
  // 出場のない学校も同じ表にし、ない値は「—」
  const NONE = "—";
  const record = (p) => p && p.appearances ? `${p.wins}-${p.losses}${p.draws ? `-${p.draws}` : ""}` : NONE;
  const champs = (p) => p && p.appearances ? String(p.championships || 0) : NONE;
  const best = (p) => esc((p && p.best) || NONE);
  // 出場した年：分かっている年をすべて並べ、通算の回数に足りない分は「ほか◯回（年不明）」。
  // 年が回数より多い（資料が合わない）学校は、年を確定として並べず「資料の年が合わない」と出す
  const years = (p) => {
    if (!p || !p.appearances) return NONE;
    const listed = p.years || [];
    if (p.years_conflict) return `資料の年が回数と合わない（${listed.join("、")}のうち${p.appearances}回）`;
    const unknown = p.unknown_years || 0;
    if (!listed.length) return unknown ? `${unknown}回（年不明）` : NONE;
    return listed.join("、") + (unknown ? `、ほか${unknown}回（年不明）` : "");
  };
  const block = (label, until, k) => {
    const t = k.total;
    const row = (name, p) => `<tr><td>${name}</td><td class="n">${p ? p.appearances : 0}</td><td class="n">${record(p)}</td>
      <td class="n">${champs(p)}</td><td>${best(p)}</td><td class="num">${years(p)}</td></tr>`;
    return `<div class="panel"><h3>${label}</h3>
      <div class="stats"><div class="stat"><b>${t.appearances}回</b><span>出場回数</span></div>
        <div class="stat"><b>${record(t)}</b><span>通算勝敗</span></div>
        <div class="stat"><b>${champs(t)}</b><span>優勝</span></div>
        <div class="stat"><b>${best(t)}</b><span>最高成績</span></div>
        <div class="stat"><b>${t.last_year ? `${t.last_year}年` : NONE}</b><span>最近の出場</span></div></div>
      <table class="list"><tr><th>内訳</th><th class="n">出場</th><th class="n">勝敗</th><th class="n">優勝</th><th>最高成績</th><th>出場した年</th></tr>
        ${row(`実際の記録（${until}まで）`, k.actual)}
        ${row("ゲーム内の記録", k.game)}
      </table>
      ${k.entries.length ? `<h3 class="sub">ゲームの中の出場</h3><table class="list zebra koshien-entries"><thead><tr><th>年</th><th>回数（実際の記録＋ゲーム）</th><th>成績</th></tr></thead><tbody>
        ${k.entries.map((e) => `<tr><td class="num"><button class="link" data-koshien-year="${e.school_year}" data-koshien-cid="${esc(e.competition_id)}">${e.year}年</button></td>
          <td>${basisTag(e.basis_label)}${countTag(e.label)}${e.champion_label ? ` ${countTag(e.champion_label)}` : ""}</td><td>${finishBadge(e.finish)}</td></tr>`).join("")}</tbody></table>` : ""}</div>`;
  };
  return block("夏の甲子園", "2025年", d.koshien.summer) + block("春の選抜", "2026年", d.koshien.spring);
}

// 部員：投手と野手で表を分け、能力（ランクと数値）と今年度の公式戦成績を出す。見出しを押すと並べ替え
const MEMBER_BASE = [
  ["bench", "入", (m) => (m.bench ? 1 : 0), (m) => (m.bench ? '<span class="bench" title="ベンチ入り">◎</span>' : ""), 1],
  ["name", "名前", (m) => m.name, (m, d) => playerLink(d.school_id, m.player_id, m.name)],
  ["grade", "学年", (m) => m.grade, (m) => `${m.grade}年`, 1],
  ["hometown", "出身", (m) => m.hometown, (m) => esc(m.hometown)],
];
const memberAbility = (key, label) => [key, label, (m) => m.abilities[key]?.value ?? -1, (m) => abilityCell(m.abilities[key]).replace(/^<td[^>]*>|<\/td>$/g, ""), 1];
const fmtAvg = (v) => v === null ? "−" : v.toFixed(3).replace(/^0/, "");
const fmtInnings = (outs) => outs === null ? "−" : `${Math.floor(outs / 3)}${outs % 3 ? ` ${outs % 3}/3` : ""}`;
const MEMBER_HANDS = ["hands", "投打", (m) => m.throws + m.bats, (m) => `${HANDS[m.throws] || m.throws}投${HANDS[m.bats] || m.bats}打${m.trait ? `<small class="trait">${esc(m.trait)}</small>` : ""}`];
const MEMBER_STATE = ["injury", "状態", (m) => (m.injury ? 2 : 0) + (m.fatigue ? 1 : 0), (m) => injuryBadge(m.injury) + fatigueBadge(m.fatigue)];
const MEMBER_TABLES = [
  ["pitchers", "投手", (m) => m.tables.includes("pitchers"), [
    ...MEMBER_BASE, MEMBER_HANDS,
    memberAbility("velocity_kmh", "球速"), memberAbility("control", "制球"), memberAbility("stamina", "スタミナ"),
    ["era", "防御率", (m) => m.stats.era ?? 1e9, (m) => m.stats.era === null ? "−" : m.stats.era.toFixed(2), 1, 1],
    ["outs", "投球回", (m) => m.stats.outs ?? -1, (m) => fmtInnings(m.stats.outs), 1],
    MEMBER_STATE,
  ]],
  // 本職が投手でも今年度に打席があれば野手の表にも出す
  ["batters", "野手", (m) => m.tables.includes("batters"), [
    ...MEMBER_BASE, ["position", "守備位置", (m) => m.position, (m) => esc(m.position)], MEMBER_HANDS,
    memberAbility("contact", "ミート"), memberAbility("power", "長打"), memberAbility("speed", "走力"), memberAbility("fielding", "守備"),
    ["average", "打率", (m) => m.stats.average ?? -1, (m) => fmtAvg(m.stats.average), 1],
    ["home_runs", "本塁打", (m) => m.stats.home_runs ?? -1, (m) => m.stats.home_runs ?? "−", 1],
    MEMBER_STATE,
  ]],
];

// 部員の絞り込み（学年・ベンチ入り）。部員の多い学校でも見やすく
const MEMBER_FILTERS = [["", "全員"], ["1", "1年"], ["2", "2年"], ["3", "3年"], ["bench", "ベンチ入り"]];

function drawMembers(body, d) {
  if (!d.members.length) { body.innerHTML = '<div class="empty">部員は選手で試合をしているときに出ます。</div>'; return; }
  const sorts = (state.schools.memberSort ||= {});
  // ベンチ入りの記録がない学校では、その絞り込みを「全員」に戻す
  if (state.schools.memberFilter === "bench" && !d.bench) state.schools.memberFilter = "";
  const filter = state.schools.memberFilter || "";
  const grades = [1, 2, 3].map((g) => `${g}年 ${d.members.filter((m) => m.grade === g).length}人`).join("・");
  const bench = d.bench ? `　ベンチ入り（${esc(d.bench.competition)}）◎ ${d.bench.count}人` : "";
  const shown = (m) => !filter || (filter === "bench" ? m.bench : String(m.grade) === filter);
  const head = `<div class="member-head"><span>部員 ${d.members.length}人（${grades}）${bench}</span>
    <span class="spacer"></span><div class="chips">${MEMBER_FILTERS.filter(([v]) => v !== "bench" || d.bench).map(([v, label]) =>
      `<button class="chip${v === filter ? " on" : ""}" data-mf="${v}">${label}</button>`).join("")}</div></div>`;
  body.innerHTML = head + MEMBER_TABLES.map(([id, title, pick, cols]) => {
    const sort = sorts[id];
    const rows = d.members.filter((m) => pick(m) && shown(m));
    if (sort) {
      const col = cols.find((c) => c[0] === sort.key);
      rows.sort((a, b) => { const x = col[2](a), y = col[2](b); return (x < y ? -1 : x > y ? 1 : 0) * sort.dir; });
    }
    return `<div class="panel"><h3>${title}<small class="muted">${rows.length}人。成績は今年度の公式戦</small></h3><table class="list members">
      <tr>${cols.map(([key, label, , , num]) => `<th class="sortable${num ? " n" : ""}${sort && sort.key === key ? " sorted" : ""}" data-table="${id}" data-k="${key}">${label}${sort && sort.key === key ? (sort.dir > 0 ? " ▲" : " ▼") : ""}</th>`).join("")}</tr>
      ${rows.map((m) => `<tr>${cols.map(([, , , cell, num]) => `<td${num ? ' class="n"' : ""}>${cell(m, d)}</td>`).join("")}</tr>`).join("")}
    </table></div>`;
  }).join("");
  body.querySelectorAll("th.sortable").forEach((th) => th.addEventListener("click", () => {
    const id = th.dataset.table, key = th.dataset.k;
    const col = MEMBER_TABLES.find((t) => t[0] === id)[3].find((c) => c[0] === key);
    const cur = sorts[id];
    // 数の列は大きい順から（防御率は小さい順から）。もう一度押すと逆
    const first = col[4] ? (col[5] ? 1 : -1) : 1;
    sorts[id] = { key, dir: cur && cur.key === key ? -cur.dir : first };
    drawMembers(body, d);
  }));
  body.querySelectorAll("[data-mf]").forEach((b) => b.addEventListener("click", () => {
    state.schools.memberFilter = b.dataset.mf;
    drawMembers(body, d);
  }));
  bindPlayerLinks(body);
}

// ---- 選手 ----

// 怪我の印と復帰の見込み
function fatigueBadge(fatigue) {
  return fatigue ? ` <span class="badge fatigue">連投の${esc(fatigue)}</span>` : "";
}

function injuryBadge(injury) {
  if (!injury) return "";
  return `<span class="badge injury">怪我（${esc(injury.label)}）</span> <span class="muted">${fmtDate(injury.return_date)}ごろ復帰</span>`;
}

function playerLink(schoolId, playerId, name, year = null) {
  return playerId ? `<span class="link" data-player="${esc(playerId)}" data-player-school="${esc(schoolId)}"${year ? ` data-player-year="${esc(year)}"` : ""}>${esc(name)}</span>` : esc(name);
}

function bindPlayerLinks(root) {
  root.querySelectorAll("[data-player]").forEach((a) => a.addEventListener("click", () =>
    openPlayer(a.dataset.playerSchool, a.dataset.player, a.dataset.playerYear ? Number(a.dataset.playerYear) : null)));
}

function openPlayer(schoolId, playerId, year = null) {
  const fromMatch = state.page === "matches" && state.matches.detail !== null;
  state.schools.detail = schoolId;
  state.schools.player = { school: schoolId, id: playerId, ...(year ? { year } : {}), ...(fromMatch ? { fromMatch: true } : {}) };
  state.schools.coach = null;
  state.page = "schools";
  renderMenu();
  renderPage();
}

function abilityCell(item) {
  if (!item || item.value == null) return '<td class="n muted">−</td>';
  return item.rank
    ? `<td class="n"><span class="rank r-${item.rank}">${item.rank}</span> <span class="muted">${item.value}</span></td>`
    : `<td class="n">${item.value}<span class="muted">km/h</span></td>`;
}

async function renderPlayer(content, target) {
  const p = await call("player", target.school, target.id, ...(target.year ? [target.year] : []));
  if (!p) return;
  const hands = `${HANDS[p.throws] || p.throws}投${HANDS[p.bats] || p.bats}打${p.trait ? `・${esc(p.trait)}` : ""}`;
  const group = (key, title) => {
    const items = p.abilities.filter((x) => x.group === key);
    // 球速は1〜100ではないので、110〜155km/hを棒の幅にする
    return items.length ? `<h3 class="sub">${title}</h3>${items.map((x) => x.rank ? abilityLine(x.label, x.rank, x.value / 100, x.value)
      : abilityLine(x.label, "", Math.max(0, Math.min(1, (x.value - 110) / 45)), `${x.value}km/h`)).join("")}` : "";
  };
  const isPitcher = p.abilities.some((x) => x.group === "pitcher") && p.position === "投";
  const abilities = p.abilities.length ? (isPitcher ? group("pitcher", "投球") + group("batter", "打撃・走塁・守備") : group("batter", "打撃・走塁・守備") + group("pitcher", "投球"))
    : '<p class="muted">今の能力は在学中の選手だけ出ます。</p>';
  const pitches = p.pitches.length ? `<div class="panel"><h3>球種</h3><table class="list"><tr><th>球種</th><th class="n">質</th><th class="n">制球</th><th class="n">割合</th></tr>
    ${p.pitches.map((x) => `<tr><td>${esc(x.label)}</td><td class="n">${x.quality}</td><td class="n">${x.command}</td><td class="n">${x.usage}%</td></tr>`).join("")}</table></div>` : "";
  const trend = p.trend.length ? `<table class="list"><tr><th>能力</th>${p.trend.map((t) => `<th class="n">${t.grade}年 ${esc(t.label)}<br><small class="muted">${t.school_year}年度</small></th>`).join("")}</tr>
    ${p.trend_keys.map((k) => `<tr><td>${esc(k.label)}</td>${p.trend.map((t) => abilityCell(t.values[k.key])).join("")}</tr>`).join("")}</table>`
    : '<div class="muted">まだ記録がありません。</div>';
  const bat = p.seasons.filter((s) => s.batting);
  const pit = p.seasons.filter((s) => s.pitching);
  const batting = bat.length ? `<table class="list"><tr><th>年度</th><th class="n">試合</th><th class="n">打席</th><th class="n">打数</th><th class="n">安打</th><th class="n">本塁打</th><th class="n">打点</th><th class="n">四球</th><th class="n">三振</th><th class="n">盗塁</th><th class="n">盗塁死</th><th class="n">牽制死</th><th class="n">併殺打</th><th class="n">失策</th><th class="n">打率</th></tr>
    ${bat.map((s) => { const b = s.batting; return `<tr><td>${s.school_year}年度（${s.grade}年）</td><td class="n">${b.games}</td><td class="n">${b.plate_appearances}</td><td class="n">${b.at_bats}</td><td class="n">${b.hits}</td><td class="n">${b.home_runs}</td><td class="n">${b.rbi}</td><td class="n">${b.walks}</td><td class="n">${b.strikeouts}</td><td class="n">${b.stolen_bases}</td><td class="n">${b.caught_stealing || 0}</td><td class="n">${b.picked_off || 0}</td><td class="n">${b.grounded_into_double_plays || 0}</td><td class="n">${b.errors || 0}</td><td class="n">${b.average}</td></tr>`; }).join("")}</table>`
    + (bat.some((s) => s.batting.catcher_steal_attempts || s.batting.passed_balls) ? `<h3 class="sub">捕手（盗塁阻止・捕逸）</h3><table class="list"><tr><th>年度</th><th class="n">企図数</th><th class="n">阻止数</th><th class="n">阻止率</th><th class="n">捕逸</th></tr>
    ${bat.filter((s) => s.batting.catcher_steal_attempts || s.batting.passed_balls).map((s) => { const b = s.batting; return `<tr><td>${s.school_year}年度（${s.grade}年）</td><td class="n">${b.catcher_steal_attempts}</td><td class="n">${b.catcher_caught_stealing}</td><td class="n">${b.catcher_steal_attempts ? (b.catcher_caught_stealing / b.catcher_steal_attempts).toFixed(3).replace(/^0/, "") : "−"}</td><td class="n">${b.passed_balls || 0}</td></tr>`; }).join("")}</table>` : "")
    + `<h3 class="sub">左右別・代打</h3><table class="list"><tr><th>年度</th><th class="n">対右投手</th><th class="n">対左投手</th><th class="n">代打</th></tr>
    ${bat.map((s) => { const b = s.batting; return `<tr><td>${s.school_year}年度（${s.grade}年）</td><td class="n">${b.vs_rhp_average}<small class="muted">（${b.vs_rhp_hits || 0}/${b.vs_rhp_at_bats || 0}）</small></td><td class="n">${b.vs_lhp_average}<small class="muted">（${b.vs_lhp_hits || 0}/${b.vs_lhp_at_bats || 0}）</small></td><td class="n">${b.pinch_hit_at_bats ? `${b.pinch_hit_average}<small class="muted">（${b.pinch_hit_hits}/${b.pinch_hit_at_bats}）</small>` : "−"}</td></tr>`; }).join("")}</table>`
    : '<div class="muted">公式戦の打席はまだありません。</div>';
  const pitching = pit.length ? `<h3 class="sub">投手</h3><table class="list"><tr><th>年度</th><th class="n">登板</th><th class="n">投球回</th><th class="n">球数</th><th class="n">被安打</th><th class="n">失点</th><th class="n">自責</th><th class="n">四球</th><th class="n">三振</th><th class="n">暴投</th><th class="n">失策</th><th class="n">防御率</th><th class="n">被打率 対右打者</th><th class="n">対左打者</th></tr>
    ${pit.map((s) => { const x = s.pitching; return `<tr><td>${s.school_year}年度（${s.grade}年）</td><td class="n">${x.games}</td><td class="n">${esc(x.innings)}</td><td class="n">${x.pitches}</td><td class="n">${x.hits_allowed}</td><td class="n">${x.runs_allowed}</td><td class="n">${x.earned_runs}</td><td class="n">${x.walks}</td><td class="n">${x.strikeouts}</td><td class="n">${x.wild_pitches || 0}</td><td class="n">${x.errors || 0}</td><td class="n">${x.era}</td><td class="n">${x.vs_rhb_average}</td><td class="n">${x.vs_lhb_average}</td></tr>`; }).join("")}</table>` : "";
  const enrolled = p.status === "在学";
  content.innerHTML = `<div class="profile flat"><div class="profile-top"><button class="btn small" id="p-back">← ${target.fromMatch ? "試合へ戻る" : esc(p.school_name)}</button>
      <h2>${esc(p.name)}</h2>
      <div class="facts"><span><button class="link" id="p-school">${esc(p.school_name)}</button>　${enrolled ? `${p.grade}年` : esc(p.status)}</span><span><b>${esc(p.position)}</b>　${hands}</span>
        <span>${esc(p.hometown)}出身</span><span>${p.entry_year}年入学</span>${p.growth_type ? `<span>成長の型 ${esc(p.growth_type)}</span>` : ""}</div>
      ${injuryBadge(p.injury)}${fatigueBadge(p.fatigue)}<div class="spacer"></div>${p.edit ? '<button class="btn small" id="p-edit">能力を編集…</button>' : ""}</div></div>
    <div class="scroll">
      <div class="trio">
        <div class="panel"><h3>今の能力</h3>${abilities}</div>
        <div>
          <div class="panel"><h3>学年ごとの能力の推移</h3>${trend}</div>
          <div class="panel"><h3>怪我の履歴</h3>${p.injuries.length
            ? `<table class="list"><tr><th>重さ</th><th>休み始めた日</th><th>復帰（見込み）</th><th class="n">日数</th></tr>
              ${p.injuries.map((i) => `<tr><td>${esc(i.label)}</td><td>${fmtDate(i.start)}</td><td>${fmtDate(i.return_date)}</td><td class="n">${i.days}</td></tr>`).join("")}</table>`
            : '<p class="muted note">怪我はしていません。</p>'}</div>
        </div>
        <div>${p.aptitudes.length ? `<div class="panel"><h3>守備位置の適性</h3>${fieldChart(p.aptitudes, p.position)}</div>` : ""}${pitches}</div>
      </div>
      <div class="panel" style="margin-top:14px"><h3>成績（公式戦）</h3><div style="overflow-x:auto">${batting}${pitching}</div></div>
    </div>`;
  $("p-school").addEventListener("click", () => openSchool(target.school));
  if (p.edit) $("p-edit").addEventListener("click", () => editPlayer(p));
  $("p-back").addEventListener("click", () => {
    if (target.fromMatch) return goHistory(nav.back, nav.forward);
    state.schools.player = null; state.schools.tab = "members"; renderPage();
  });
}

// 守備位置の適性：グラウンドの上に、守備位置ごとのランクと値を置く。主な守備位置は塗りつぶす
const FIELD_SPOTS = { P: [150, 146], C: [150, 214], "1B": [219, 140], "2B": [186, 102], "3B": [81, 140], SS: [114, 102], LF: [62, 66], CF: [150, 36], RF: [238, 66] };
function fieldChart(items, position) {
  const spots = items.filter((x) => FIELD_SPOTS[x.key]).map((x) => {
    const [cx, cy] = FIELD_SPOTS[x.key];
    const rank = x.rank || "G";
    return `<g class="r-${rank}"><title>${esc(x.label)} ${x.value}</title><circle class="${x.label === position ? "main" : ""}" cx="${cx}" cy="${cy}" r="14"/>
      <text class="fr" x="${cx}" y="${cy + 5.5}">${rank}</text><text class="fl" x="${cx}" y="${cy + 27}">${esc(x.label)} ${x.value}</text></g>`;
  }).join("");
  return `<svg class="field" viewBox="0 0 300 246" width="300" height="246" role="img" aria-label="守備位置の適性">
    <path class="grass" d="M150 222L8 80Q150 -74 292 80Z"/><path class="dirt" d="M150 224L66 140Q150 50 234 140Z"/>
    <path class="grass" d="M150 196L101 147L150 98L199 147Z"/><path class="chalk" d="M150 214L18 82M150 214L282 82"/>${spots}</svg>`;
}

async function editPlayer(p) {
  const e = p.edit;
  const numeric = (f, prefix) => `<label>${esc(f.label)}<input type="number" id="${prefix}-${f.key}" required min="${f.minimum}" max="${f.maximum}" step="1" value="${f.value}"></label>`;
  const pitchOptions = (value) => e.pitch_types.map((t) => `<option value="${esc(t.key)}" ${t.key === value ? "selected" : ""}>${esc(t.label)}</option>`).join("");
  const pitchRow = (pitch = { pitch_type: "slider", quality: 50, command: 50, usage: 1 }) => `<tr><td><select class="pe-type">${pitchOptions(pitch.pitch_type)}</select></td>${["quality", "command", "usage"].map((k) => `<td><input class="pe-${k}" type="number" required min="1" max="100" step="1" value="${pitch[k]}"></td>`).join("")}<td><button type="button" class="btn small pe-remove">削除</button></td></tr>`;
  const body = `<p>怪我・復帰の補正を掛ける前の能力を編集します。保存後も成長と怪我の経過は続きます。</p>
    <fieldset><legend>能力</legend><div class="ability-edit-grid">${e.fields.map((f) => numeric(f, "pe")).join("")}</div></fieldset>
    <fieldset><legend>左右の得意・不得意</legend><label>特性<select id="pe-trait">${e.trait_options.map((o) => `<option value="${esc(o.key)}" ${(e.trait || "") === o.key ? "selected" : ""}>${esc(o.label)}</option>`).join("")}</select></label></fieldset>
    <fieldset><legend>守備適性</legend><div class="ability-edit-grid">${e.aptitudes.map((f) => numeric(f, "pa")).join("")}</div></fieldset>
    ${e.pitches.length ? `<fieldset><legend>球種</legend><p>2〜${e.max_pitches}種類・ストレート必須・重複なし・割合の合計100にしてください。</p>
      <table class="list pitch-edit"><thead><tr><th>球種</th><th>質</th><th>制球</th><th>割合</th><th></th></tr></thead><tbody id="pe-pitches">${e.pitches.map((p) => pitchRow(p)).join("")}</tbody></table>
      <button class="btn small" id="pe-add" type="button">球種を追加</button></fieldset>` : ""}
    ${e.history.length ? `<p>前回の編集：${esc(e.history[e.history.length - 1].date)}</p>` : ""}`;
  const updated = await ask({ title: `${p.name} の能力を編集`, body, ok: "保存する",
    mount: () => {
      if (!e.pitches.length) return;
      $("pe-pitches").addEventListener("click", (event) => {
        if (event.target.classList.contains("pe-remove")) event.target.closest("tr").remove();
      });
      $("pe-add").addEventListener("click", () => {
        if ($("pe-pitches").rows.length >= e.max_pitches) return;
        $("pe-pitches").insertAdjacentHTML("beforeend", pitchRow());
      });
    },
    submit: async () => {
      const payload = Object.fromEntries(e.fields.map((f) => [f.key, $(`pe-${f.key}`).valueAsNumber]));
      payload.position_aptitude = Object.fromEntries(e.aptitudes.map((f) => [f.key, $(`pa-${f.key}`).valueAsNumber]));
      payload.platoon_trait = $("pe-trait").value || null;
      if (e.pitches.length) payload.pitch_repertoire = Array.from($("pe-pitches").rows).map((row) => ({
        pitch_type: row.querySelector(".pe-type").value,
        ...Object.fromEntries(["quality", "command", "usage"].map((key) => [key, row.querySelector(`.pe-${key}`).valueAsNumber])),
      }));
      return api().edit_player(p.school_id, p.player_id, payload);
    },
  });
  if (!updated) return;
  state.schools.data = null;
  showToast("能力を保存しました");
  renderPage();
}

async function schoolGames(body, d) {
  const st = state.schools;
  st.gamesYear = st.gamesYear && d.years.includes(st.gamesYear) ? st.gamesYear : d.school_year;
  const data = await call("school_matches", d.school_id, st.gamesYear);
  if (!data) return;
  body.innerHTML = `<div class="member-head"><select id="sg-year" aria-label="年度">${d.years.map((y) => `<option value="${y}" ${y === st.gamesYear ? "selected" : ""}>${y}年度</option>`).join("")}</select></div>
    <div class="panel"><table class="list"><tr><th>日</th><th>大会</th><th>回戦</th><th>相手</th><th>勝敗</th><th class="n">スコア</th><th></th></tr>
    ${data.matches.map((m) => `<tr class="click" data-year="${m.school_year}" data-cid="${esc(m.competition_id)}" data-id="${esc(m.match_id)}">
      <td class="num">${fmtDate(m.match_date)}</td><td>${esc(m.competition_name)}${m.union_name ? `<br><small class="union">連合（${esc(m.union_name)}）</small>` : ""}</td><td>${esc(m.round_name)}</td>
      <td>${esc(m.opponent_name)}</td><td class="${m.won ? "mark-w" : "mark-l"}">${m.won ? "○" : "●"}</td><td class="n">${m.score}-${m.opponent_score}</td><td class="muted">${esc(m.called || "")}</td></tr>`).join("")
      || '<tr><td class="muted">試合はありません</td></tr>'}</table></div>`;
  $("sg-year").addEventListener("change", (e) => { st.gamesYear = Number(e.target.value); renderPage(); });
  body.querySelectorAll("tr.click").forEach((tr) => tr.addEventListener("click", () =>
    openMatch(Number(tr.dataset.year), tr.dataset.cid, tr.dataset.id)));
}

// ---- セーブ ----

// 確かめる・名前を聞く小さなダイアログ。OK なら入力（入力がなければ true）、やめたら null
function ask({ title, body = "", input = null, ok = "OK", mount = null, submit = null }) {
  const dialog = $("ask-dialog");
  $("ask-title").textContent = title;
  $("ask-body").innerHTML = body + '<p id="ask-error" class="edit-error" role="alert" hidden></p>';
  $("ask-ok").textContent = ok;
  const field = $("ask-input");
  field.hidden = input === null;
  field.value = input ?? "";
  const form = dialog.querySelector("form");
  $("ask-cancel").onclick = () => dialog.close("cancel");
  return new Promise((resolve) => {
    let saved = null;
    let saving = false;
    const handler = async (event) => {
      if (!submit || event.submitter?.value === "cancel") return;
      event.preventDefault();
      if (saving) return;
      saving = true;
      const controls = Array.from(form.querySelectorAll("input, select, button"), (node) => [node, node.disabled]);
      controls.forEach(([node]) => { node.disabled = true; });
      $("ask-error").hidden = true;
      try {
        saved = await submit();
        if (!saved || saved.error) throw new Error(saved?.error || "保存できませんでした");
        dialog.close("ok");
      } catch (error) {
        $("ask-error").textContent = error.message || String(error);
        $("ask-error").hidden = false;
        $("ask-error").scrollIntoView({ block: "nearest" });
      } finally {
        saving = false;
        controls.forEach(([node, disabled]) => { node.disabled = disabled; });
      }
    };
    form.addEventListener("submit", handler);
    // 保存中にEscapeで閉じて別の編集を開くのを防ぐ。
    const cancel = (event) => { if (saving) event.preventDefault(); };
    dialog.addEventListener("cancel", cancel);
    dialog.addEventListener("close", () => {
      form.removeEventListener("submit", handler);
      dialog.removeEventListener("cancel", cancel);
      if (dialog.returnValue !== "ok") return resolve(null);
      resolve(submit ? saved : input === null ? true : field.value.trim());
    }, { once: true });
    dialog.returnValue = "";
    dialog.showModal();
    if (mount) mount();
    if (input !== null) field.select();
  });
}

async function renderSaves(content) {
  content.innerHTML = `<div class="head"><h2>セーブ</h2>
      <span class="muted">${state.noSession ? "遊ぶセーブを読み込むか、新しく始めてください。" : "日付を進めるたびに自動でセーブしています。"}</span><div class="spacer"></div>
      <button class="btn" id="sv-save" type="button">今すぐセーブ</button>
      <button class="btn primary" id="sv-new" type="button">新しく始める…</button></div>
    <div class="scroll"><div class="panel" id="sv-body"><p class="muted">読み込み中…</p></div><div id="sv-setting"></div></div>`;
  $("sv-save").disabled = state.noSession;
  $("sv-save").addEventListener("click", async () => {
    const data = await call("save_now");
    if (data) { showToast("セーブしました"); drawSaves(data); }
  });
  $("sv-new").addEventListener("click", newSave);
  const data = await call("saves");
  if (data && state.page === "saves") drawSaves(data);
}

function drawSaves(data) {
  const body = $("sv-body");
  if (!body) return;
  state.injuryLevels = data.injury;
  const setting = $("sv-setting");
  if (setting) {
    const inj = data.injury;
    setting.innerHTML = inj.current ? `<div class="panel"><h3>遊んでいるセーブの設定</h3><label class="setting">怪我の頻度<select id="sv-injury">${inj.levels.map((l) =>
      `<option value="${esc(l.id)}"${l.id === inj.current ? " selected" : ""}>${esc(l.label)}</option>`).join("")}</select></label></div>` : "";
    const select = $("sv-injury");
    if (select) select.addEventListener("change", async () => {
      const result = await call("set_injury_level", select.value);
      if (result) { showToast("怪我の頻度を変えました"); drawSaves(result); }
    });
  }
  if (!data.slots.length) {
    body.innerHTML = `<div class="empty">セーブはまだありません。「新しく始める…」から始めてください。</div>`;
    return;
  }
  body.innerHTML = `<table class="list"><thead><tr>
      <th>名前</th><th>ゲームの日付</th><th>保存した日時</th><th></th></tr></thead><tbody>
    ${data.slots.map((row) => `<tr class="${row.current ? "current" : ""}" data-slot="${esc(row.slot_id)}">
      <td class="strong">${esc(row.title)}${row.current ? `<span class="tag">遊んでいるセーブ</span>` : ""}</td>
      <td>${esc(row.date_label)}</td><td>${esc(row.saved_at)}</td>
      <td class="actions">
        ${row.current ? "" : `<button class="btn small" data-act="open" type="button"${row.loadable ? "" : " disabled"}>読み込む</button>`}
        <button class="btn small" data-act="rename" type="button">名前を変える</button>
        <button class="btn small" data-act="recover" type="button">前の状態に戻す…</button>
        ${row.current ? "" : `<button class="btn small" data-act="delete" type="button">削除</button>`}
      </td></tr>`).join("")}</tbody></table>`;
  body.querySelectorAll("button[data-act]").forEach((button) => button.addEventListener("click", () => {
    const slot = button.closest("tr").dataset.slot;
    const row = data.slots.find((r) => r.slot_id === slot);
    ({ open: openSave, rename: renameSave, recover: recoverSave, delete: deleteSave })[button.dataset.act](row);
  }));
}

async function renameSave(row) {
  const title = await ask({ title: "名前を変える", input: row.title });
  if (!title) return;
  const data = await call("rename_save", row.slot_id, title);
  if (data) drawSaves(data);
}

async function deleteSave(row) {
  const ok = await ask({
    title: "セーブを削除する",
    body: `「${esc(row.title)}」を削除します。自動セーブと前の状態も消え、元に戻せません。`,
    ok: "削除する",
  });
  if (!ok) return;
  const data = await call("delete_save", row.slot_id);
  if (data) { showToast("削除しました"); drawSaves(data); }
}

async function recoverSave(row) {
  const data = await call("recovery", row.slot_id);
  if (!data) return;
  const rows = data.sources.filter((s) => s.valid);
  if (!rows.length) return showToast("戻せる状態がありません", true);
  const body = `<div>戻す状態を選んでください。選んだ状態を手動セーブにして読み込みます。</div>
    <table class="list"><tbody>${rows.map((s, i) => `<tr>
      <td><label><input type="radio" name="ask-source" value="${esc(s.source)}"${i ? "" : " checked"}> ${esc(s.label)}</label></td>
      <td>${esc(s.date_label)}</td><td>${esc(s.saved_at)}</td></tr>`).join("")}</tbody></table>`;
  if (!await ask({ title: `「${row.title}」を前の状態に戻す`, body, ok: "戻して読み込む" })) return;
  const source = ($("ask-body").querySelector("input[name=ask-source]:checked") || {}).value;
  if (source) switchSave("open_save", row.slot_id, source);
}

async function openSave(row) {
  const ok = await ask({
    title: "セーブを読み込む",
    body: `「${esc(row.title)}」（${esc(row.date_label)}）を読み込みます。${state.noSession ? "" : "今のセーブの進み具合は自動セーブに残っています。"}`,
    ok: "読み込む",
  });
  if (ok) switchSave("open_save", row.slot_id, "latest");
}

async function newSave() {
  const title = await ask({
    title: "新しく始める",
    body: `<div>2026年4月1日から新しく始めます。${state.noSession ? "" : "今のセーブの進み具合は自動セーブに残っています。"}</div>
      <label class="field">スロット名（空なら自動）<input class="ask-input" id="ask-slot" type="text" maxlength="64" placeholder="slot01"></label>
      <label class="field">シード（空なら自動）<input class="ask-input" id="ask-seed" type="text" inputmode="numeric" maxlength="10"></label>
      ${state.injuryLevels ? `<label class="field">怪我の頻度（遊んでいる途中でもセーブの画面で変えられます）<select id="ask-injury">${state.injuryLevels.levels.map((l) =>
        `<option value="${esc(l.id)}"${l.id === state.injuryLevels.default ? " selected" : ""}>${esc(l.label)}</option>`).join("")}</select></label>` : ""}
      <label class="field">名前</label>`,
    input: "新しいセーブ",
    ok: "始める",
  });
  if (title === null) return;
  if (!title) return showToast("名前を入れてください", true);
  switchSave("new_save", title, $("ask-slot").value.trim(), $("ask-seed").value.trim(),
    ($("ask-injury") || {}).value || "");
}

// セーブを切り替える（その間は他の呼び出しをしない）
async function switchSave(name, ...args) {
  setBusy(true);
  $("progress-title").textContent = name === "new_save" ? "新しく始めています" : "セーブを読み込んでいます";
  $("progress-date").textContent = "";
  $("progress-fill").style.width = "100%";
  let result;
  try {
    result = await api()[name](...args);
  } finally {
    setBusy(false);
  }
  if (result.error) return showToast(result.error, true);
  state.noSession = false;
  setBusy(false);
  // 別のセーブの画面へは戻らない
  Object.assign(nav, { back: [], forward: [], current: null });
  state.competitions = { filter: { year: "", segment: "", level: "", status: "" }, view: null };
  state.recordsYear = null;
  state.recordsTab = "year";
  state.recordsBest8 = {};
  state.recordsEntrants = {};
  state.recordsPlayers = {};
  state.recordsRankings = {};
  state.matches = { date: "", detail: null };
  state.schools = { ...state.schools, data: null, view: [], selected: null, detail: null, tab: "overview", player: null, coach: null };
  state.bracket = null;
  renderHeader(result.header);
  showToast(name === "new_save" ? "新しく始めました" : "読み込みました");
  showPage("today");
}

// ---- 日付を進める ----

async function advance(options) {
  setBusy(true);
  if (options.mode === "day") {
    // 1日のときは、その日の試合を行っている間の表示だけにする
    $("progress-title").textContent = "試合を行っています";
    $("progress-sub").textContent =
      `${fmtDate(state.header.date)}の${state.header.today_match_count}試合を行っています`;
    $("progress-fill").style.width = "100%";
  }
  const poll = options.mode === "day" ? null : setInterval(updateProgress, 250);
  let result;
  try {
    result = await api().advance(options);
  } finally {
    if (poll) clearInterval(poll);
    setBusy(false);
  }
  if (result.error) {
    showToast(result.error, true);
    return;
  }
  renderHeader(result.header);
  renderPage();
  const parts = [`${result.played_match_count}試合を行いました`];
  if (result.stopped_reason) {
    parts.unshift(result.stop_message || STOP_MESSAGES[result.stopped_reason] || "");
  }
  showToast(parts.filter(Boolean).join("。"));
}

function setBusy(busy) {
  state.busy = busy;
  $("btn-day").disabled = busy || state.noSession;
  $("btn-bulk").disabled = busy || state.noSession;
  $("progress").hidden = !busy;
  if (busy) {
    $("progress-title").textContent = "日付を進めています";
    $("progress-date").textContent = state.header ? fmtDate(state.header.date, { weekday: false }) : "";
    $("progress-sub").textContent = "";
    $("progress-fill").style.width = "0";
  }
}

async function updateProgress() {
  // 進めている間に呼ぶのは progress() だけ
  const progress = await api().progress();
  if (!progress.running) return;
  $("progress-date").textContent = fmtDate(progress.current_date, { weekday: false });
  $("progress-sub").textContent = `${progress.advanced_days}日進み、${progress.played_match_count.toLocaleString()}試合を行いました`;
  const fill = $("progress-fill");
  if (progress.target_date) {
    const start = Date.parse(progress.from_date);
    const ratio = (Date.parse(progress.current_date) - start) / Math.max(1, Date.parse(progress.target_date) - start);
    fill.style.width = `${Math.min(100, Math.round(ratio * 100))}%`;
  } else {
    fill.style.width = `${(progress.advanced_days * 7) % 100}%`;
  }
}

function renderBulkStartOptions() {
  const { groups, individual } = state.header.upcoming_competitions;
  const pref = $("bulk-start-prefecture").value;
  const select = $("bulk-start-competition");
  const selected = select.value;
  const option = (row, value) =>
    `<option value="${esc(value)}">${esc(row.name)}（${fmtDate(row.start_date, { weekday: false })}から）</option>`;
  const groupOptions = groups.map((row) => option(row, `group|${row.competition_group}`)).join("");
  const individualOptions = individual.filter((row) => !pref || row.prefectures.includes(pref))
    .map((row) => option(row, `individual|${row.competition_id}|${row.school_year}`)).join("");
  select.innerHTML =
    (groupOptions ? `<optgroup label="まとまり">${groupOptions}</optgroup>` : "") +
    (individualOptions ? `<optgroup label="個別の大会">${individualOptions}</optgroup>` : "");
  if (Array.from(select.options).some((row) => row.value === selected)) select.value = selected;
}

function openBulkDialog() {
  if (state.busy) return;
  const select = $("bulk-competition");
  select.innerHTML = state.header.active_competitions.map((row) =>
    `<option value="${row.school_year}|${esc(row.competition_id)}">${esc(row.short_name)}</option>`).join("");
  const upcoming = state.header.upcoming_competitions;
  const empty = !upcoming.individual.length;
  const startMode = $("bulk-start-mode");
  if (empty && startMode.checked) {
    $("bulk-form").querySelector('[value="next_match_day"]').checked = true;
  }
  startMode.disabled = empty;
  $("bulk-start-options").hidden = empty;
  $("bulk-start-empty").hidden = !empty;
  const pref = $("bulk-start-prefecture");
  pref.innerHTML = '<option value="">すべての都道府県</option>' +
    upcoming.prefectures.map(([code, name]) =>
      `<option value="${esc(code)}">${esc(name)}</option>`).join("");
  pref.disabled = !upcoming.prefectures.length;
  $("bulk-start-competition").replaceChildren();
  renderBulkStartOptions();
  const dateInput = $("bulk-date");
  dateInput.min = state.header.date;
  if (!dateInput.value || dateInput.value <= state.header.date) dateInput.value = "";
  const dialog = $("bulk-dialog");
  dialog.returnValue = "";
  dialog.showModal();
}

function onBulkClose(event) {
  if (event.target.returnValue !== "start") return;
  const mode = $("bulk-form").elements.mode.value;
  const options = { mode, stop_at_big_scene: $("bulk-stop-big").checked };
  if (mode === "competition_start") {
    const [kind, id, year] = $("bulk-start-competition").value.split("|");
    if (!id) return showToast("大会を選んでください", true);
    if (kind === "group") options.competition_group = id;
    else {
      options.competition_id = id;
      options.school_year = Number(year);
    }
  }
  if (mode === "competition_end") {
    const [year, competitionId] = $("bulk-competition").value.split("|");
    if (!competitionId) return showToast("大会を選んでください", true);
    options.school_year = Number(year);
    options.competition_id = competitionId;
  }
  if (mode === "date") {
    options.target_date = $("bulk-date").value;
    if (!options.target_date) return showToast("日付を選んでください", true);
  }
  advance(options);
}

// ---- 起動 ----

async function start() {
  const shell = await call("shell");
  if (!shell) return;
  applyTheme(shell.theme);
  document.body.classList.remove("booting");
  state.menu = shell.menu;
  state.ranks = Object.entries(shell.ability_ranks || {}).sort((a, b) => b[1] - a[1]);
  state.tileMap = shell.tile_map || null;
  if (shell.header) {
    renderHeader(shell.header);
  } else {
    // 起動時にセーブを選ぶ
    state.noSession = true;
    state.page = "saves";
    $("date-sub").textContent = "セーブを選んでください";
  }
  renderMenu();
  renderPage();
  setBusy(false);
  $("btn-day").addEventListener("click", () => advance({ mode: "day" }));
  $("btn-bulk").addEventListener("click", openBulkDialog);
  $("btn-back").addEventListener("click", () => goHistory(nav.back, nav.forward));
  $("btn-forward").addEventListener("click", () => goHistory(nav.forward, nav.back));
  $("btn-theme").addEventListener("click", toggleTheme);
  $("bulk-start-prefecture").addEventListener("change", () => {
    renderBulkStartOptions();
    $("bulk-start-mode").checked = true;
  });
  $("bulk-start-competition").addEventListener("change", () => {
    $("bulk-start-mode").checked = true;
  });
  // 大会・日付を選んだら、その進め方を選んだことにする
  $("bulk-competition").addEventListener("change", () => { $("bulk-end-mode").checked = true; });
  $("bulk-date").addEventListener("change", () => { $("bulk-date-mode").checked = true; });
  $("bulk-dialog").addEventListener("close", onBulkClose);
}

window.addEventListener("pywebviewready", start);
