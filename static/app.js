const $ = id => document.getElementById(id);
const STATUS = {new: "New", in_progress: "In progress", done: "Done"};
const NEXT = {new: ["in_progress", "Start repair", "wrench"], in_progress: ["done", "Mark done", "check"]};
const PRIORITY = {urgent: "Urgent", high: "High", medium: "Medium", low: "Low"};
const STATES = {stopped: ["Stopped", "stopped"], needs_repair: ["Needs repair", "warning"], under_repair: ["Under repair", "wrench"]};
const ROLES = {technician: ["Technician", "wrench"], engineer: ["Engineer", "engineer"], supervisor: ["Supervisor", "supervisor"]};
const TITLES = {orders: "Work orders", machines: "Machines with open faults", team: "Team accounts"};
const YES_NO = ["machine_stopped", "injuries", "damage"];
const FIELDS = {
  machine: "Machine", location: "Location", description: "Fault", status: "Status", priority: "Priority",
  machine_stopped: "Machine stopped", injuries: "Injuries", injury_details: "Injury details",
  damage: "Property damage", damage_details: "Damage details",
};
const FILTERS = {
  open: f => f.status !== "done",
  urgent: f => f.status !== "done" && f.priority === "urgent",
  stopped: f => f.status !== "done" && f.machine_stopped,
  repair: f => f.status === "in_progress",
  done: f => f.status === "done",
};
// The first match wins. The names can be English or Arabic.
const MACHINE_ICONS = [["pump", /pump|مضخ/i], ["compressor", /compressor|ضاغط|كمبر/i], ["saw", /\bsaw|منشار/i], ["lathe", /lathe|مخرط/i],
  ["conveyor", /conveyor|belt|سير/i], ["robot", /robot|روبوت/i], ["forklift", /forklift|رافع|شوك/i], ["drill", /drill|مثقاب|دريل/i], ["furnace", /furnace|oven|boiler|فرن|غلاي/i]];
const machineIcon = name => MACHINE_ICONS.find(([, words]) => words.test(name))?.[0] || "machine";

let me, faults = [], machines = [], view = "orders", filter = "open", seen = "", loads = 0;

// --- Helpers ---
function el(tag, text = "", parent, className = "") {
  const node = document.createElement(tag);
  node.textContent = text;  // what people type never runs as HTML
  if (className) node.className = className;
  if (parent) parent.append(node);
  return node;
}

function icon(name, parent) {
  const make = tag => document.createElementNS("http://www.w3.org/2000/svg", tag);
  const picture = make("svg"), use = make("use");
  picture.setAttribute("class", "icon");
  picture.setAttribute("aria-hidden", "true");
  use.setAttribute("href", "/static/icons.svg#" + name);
  picture.append(use);
  parent.append(picture);
}

function button(name, text, parent, className = "") {
  const node = el("button", "", parent, className);
  node.type = "button";
  icon(name, node);
  node.append(text);
  return node;
}

function machineName(fault, parent) {
  const box = el("div", "", parent, "what");
  icon(machineIcon(fault.machine), box);
  const words = el("span", "", box);
  el("b", fault.machine, words).dir = "auto";
  if (fault.location) el("small", fault.location, words).dir = "auto";
}

function face(name, parent) {
  el("span", [...name].slice(0, 2).join("").toUpperCase(), parent, "face").setAttribute("aria-hidden", "true");
}

// Times come from the server in UTC
const when = utc => new Date(utc.replace(" ", "T") + "Z");
const fullTime = utc => when(utc).toLocaleString("en-GB", {dateStyle: "medium", timeStyle: "short"});
function timeAgo(utc) {
  const minutes = Math.floor((Date.now() - when(utc)) / 60000);
  if (minutes < 1) return "Just now";
  if (minutes < 60) return minutes + " min ago";
  if (minutes < 1440) return Math.floor(minutes / 60) + " h ago";
  return Math.floor(minutes / 1440) + " d ago";
}

// So a search for "المضخه ٣" also finds "المضخة 3"
const plain = text => text.toLowerCase().replace(/[أإآ]/g, "ا").replace(/ة/g, "ه").replace(/ى/g, "ي")
  .replace(/[٠-٩]/g, digit => "٠١٢٣٤٥٦٧٨٩".indexOf(digit)).trim();

let toastTimer;
function say(text, bad = false) {
  const toast = $("toast");
  toast.textContent = text;
  toast.className = bad ? "bad" : "";
  if (toast.matches(":popover-open")) toast.hidePopover();
  toast.showPopover();  // above an open window
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => toast.hidePopover(), 6000);
}

// --- Talking to the server ---
async function api(url, method = "GET", body) {
  const res = await fetch(url, {method, headers: {"Content-Type": "application/json"}, body: body && JSON.stringify(body),
    // One request without an answer must not stop the page from refreshing
    signal: method === "GET" ? AbortSignal.timeout(8000) : undefined});
  if (res.status === 401) {
    const back = location.hash.startsWith("#order-") ? "?next=" + encodeURIComponent("/" + location.hash) : "";
    location.href = "/login" + back;
  }
  const data = await res.json().catch(() => ({}));
  if (res.ok) return data;
  const error = new Error(typeof data.detail === "string" ? data.detail : "This was not saved. Check the form and try again.");
  error.status = res.status;
  error.similar = data.detail?.similar;
  throw error;
}

// Runs something that may fail, and shows why it did
async function attempt(action, place) {
  const show = text => { if (place) place.textContent = text; else if (text) say(text, true); };
  show("");
  try {
    await action();
  } catch (error) {
    show(error.status ? error.message : "Sanad is not answering. Try again.");
  }
}

function onSubmit(form, action) {
  form.onsubmit = async (event) => {
    event.preventDefault();
    const send = form.querySelector("button:not([type=button])");
    send.disabled = true;  // a second press must not send it twice
    await attempt(() => action(Object.fromEntries(new FormData(form))), form.querySelector(".error"));
    send.disabled = false;
  };
}

// --- Keeping the page fresh ---
async function load() {
  const turn = ++loads;
  const answers = await Promise.all([api("/faults"), api("/machines")]);
  if (turn !== loads) return;  // a newer request is on its way
  const now = JSON.stringify(answers);
  if (now !== seen) {
    seen = now;
    [faults, machines] = answers;
    draw();
  }
  for (const node of document.querySelectorAll("[data-time]")) node.textContent = timeAgo(node.dataset.time);
}

async function keepFresh() {
  try {
    await load();
    $("offline").hidden = true;
  } catch {
    $("offline").hidden = false;  // try again on the next round
  }
  setTimeout(keepFresh, 3000);
}

function draw() {
  $("orderCount").textContent = faults.filter(FILTERS.open).length;
  $("machineCount").textContent = machines.length;
  const key = document.activeElement.dataset.key;
  drawOrders();
  drawMachines();
  if (key) document.querySelector(`[data-key="${key}"]`)?.focus({preventScroll: true});
  if ($("order").open && $("correct").hidden) showOrder(openOrder);
}

// --- Pages. The address says which one is open, so Back and a link to an order both work ---
function route() {
  const order = location.hash.match(/^#order-(\d+)$/);
  if (order) return showOrder(Number(order[1]));
  if ($("order").open) $("order").close();
  const asked = location.hash.slice(1);
  view = asked === "machines" || (asked === "team" && me.role === "supervisor") ? asked : "orders";
  showView();
  scrollTo(0, 0);
}

function showView() {
  $("title").textContent = TITLES[view];
  $("newReport").hidden = view === "team";
  for (const part of document.querySelectorAll("[data-view]")) part.hidden = part.dataset.view !== view;
  for (const link of document.querySelectorAll("nav a[href^='#']")) {
    if (link.hash === "#" + view) link.setAttribute("aria-current", "page"); else link.removeAttribute("aria-current");
  }
  document.querySelector("nav [aria-current]").scrollIntoView({block: "nearest", inline: "center"});  // on a phone the menu is wider than the screen
  if (view === "team") attempt(loadUsers);
}

// --- Work orders ---
function setFilter(name) {
  filter = name;
  drawOrders();
}
for (const card of document.querySelectorAll("[data-filter]")) card.onclick = () => setFilter(card.dataset.filter);
$("showOpen").onclick = () => setFilter("open");
$("showDone").onclick = () => setFilter("done");
$("search").oninput = () => drawOrders();

function drawOrders() {
  for (const card of document.querySelectorAll("[data-filter]")) {
    card.querySelector("b").textContent = faults.filter(FILTERS[card.dataset.filter]).length;
    card.setAttribute("aria-pressed", card.dataset.filter === filter);
  }
  const done = filter === "done", words = plain($("search").value);
  $("showOpen").setAttribute("aria-pressed", !done);
  $("showDone").setAttribute("aria-pressed", done);
  $("lastColumn").textContent = done ? "" : "Next step";

  const list = faults.filter(FILTERS[filter])
    .filter(f => plain(`#${f.id} ${f.machine} ${f.location} ${f.description}`).includes(words));
  if (done) list.sort((a, b) => b.id - a.id);  // the open ones are sorted by priority
  $("rows").replaceChildren();
  for (const f of list) drawOrder(f);
  $("table").hidden = !list.length;
  $("noOrders").hidden = Boolean(list.length);
  $("noOrders").textContent = words ? "No order matches your search."
    : {open: "No open orders. If a machine has a fault, press Report a fault.", done: "No repairs are done yet."}[filter] || "No orders here.";
}

function drawOrder(f) {
  const row = el("tr", "", $("rows"));
  row.onclick = (event) => {
    if (!event.target.closest("a, button, select") && !String(getSelection())) location.hash = "order-" + f.id;
  };
  const link = el("a", "#" + f.id, el("td", "", row));
  link.href = "#order-" + f.id;
  link.setAttribute("aria-label", "Open order #" + f.id);
  link.dataset.key = "open-" + f.id;
  const machine = el("th", "", row);
  machine.scope = "row";
  machineName(f, machine);

  const fault = el("td", "", row);
  el("p", f.description, fault).dir = "auto";
  drawTags(f, fault);
  if (needsCheck(f)) el("small", "Check that nobody is hurt.", fault, "careful");

  drawPriority(f, el("td", "", row));

  const status = el("td", "", row, "status " + f.status);
  el("b", STATUS[f.status], status);
  const more = el("small", "", status);
  if (f.status === "new") {
    el("span", timeAgo(f.created_at), more).dataset.time = f.created_at;
    more.append(", ", el("bdi", f.reported_by));
  } else if (f.assigned_to) {
    more.append("by ", el("bdi", f.assigned_to));
  }
  const last = el("td", "", row);
  if (NEXT[f.status]) return nextStep(f, last);
  const details = el("button", "Details", last);
  icon("next", details);
  details.setAttribute("aria-label", "Details of order #" + f.id);
  details.dataset.key = "details-" + f.id;
  details.onclick = () => { location.hash = "order-" + f.id; };
}

// Thiqa cannot see people, so a person should check, until one adds to the report
const needsCheck = f => f.sensor && !f.checked_by_person && f.status !== "done";

function drawTags(f, parent) {
  const tags = [["injury", "Injury", f.injuries], ["stopped", "Machine stopped", f.machine_stopped],
    ["damage", "Damage", f.damage], ["thiqa", "From Thiqa", f.sensor]].filter(([, , shown]) => shown);
  if (!tags.length) return;
  const box = el("div", "", parent, "tags");
  for (const [name, text] of tags) {
    const tag = el("span", "", box, "tag" + (name === "thiqa" ? " thiqa" : ""));
    icon(name, tag);
    tag.append(text);
  }
}

// Engineers and supervisors can change it. An injury is always urgent.
function drawPriority(f, parent) {
  const className = "chip " + f.priority;
  if (me.role === "technician" || f.injuries || f.status === "done") return el("span", PRIORITY[f.priority], parent, className);
  const select = el("select", "", parent, className);
  select.setAttribute("aria-label", "Priority of order #" + f.id);
  select.dataset.key = "priority-" + f.id;
  for (const [value, label] of Object.entries(PRIORITY)) select.add(new Option(label, value));
  select.value = f.priority;
  select.onchange = () => attempt(async () => {
    try {
      await api(`/faults/${f.id}/priority`, "PATCH", {priority: select.value});
    } finally {
      select.value = f.priority;  // if it was not saved, the old one is still true
    }
    await load();
  });
}

function nextStep(f, parent, className = "") {
  const [status, label, picture] = NEXT[f.status];
  const node = button(picture, label, parent, className);
  node.setAttribute("aria-label", `${label}, order #${f.id}`);
  node.dataset.key = "next-" + f.id;
  node.onclick = (event) => {
    if (event.detail > 1) return;  // a double click must not start a repair and finish it too
    attempt(async () => { await api("/faults/" + f.id, "PATCH", {status}); await load(); });
  };
}

// --- One order, with every field, so "No" and "Not given" are never confused ---
let openOrder = 0;
async function showOrder(id) {
  let f;
  try {
    f = await api("/faults/" + id);
  } catch (error) {
    say(error.status ? error.message : "Sanad is not answering. Try again.", true);
    $("order").close();
    return leaveOrder();
  }
  openOrder = id;
  // Thiqa cannot see people or damage, so its "no" means "not known"
  const yesNo = value => value ? "Yes" : f.sensor && !f.checked_by_person ? "Not known" : "No";
  const facts = [
    ["Status", STATUS[f.status]],
    ["Repair by", f.assigned_to || "Nobody yet"],
    ["Machine stopped", yesNo(f.machine_stopped)],
    ["Injuries", yesNo(f.injuries)],
    ["Property damage", yesNo(f.damage)],
    f.injuries && ["Injury details", f.injury_details, true],
    f.damage && ["Damage details", f.damage_details, true],
    ["Reported by", `${f.reported_by}, ${fullTime(f.created_at)}`, true],
  ].filter(Boolean);

  const about = $("about"), key = about.contains(document.activeElement) && document.activeElement.dataset.key;
  $("orderTitle").textContent = "Order #" + f.id;
  about.replaceChildren();
  machineName({machine: f.machine, location: f.location || "Location not given"}, about);
  el("p", f.description, about).dir = "auto";
  drawTags(f, about);
  if (needsCheck(f)) el("p", "Thiqa opened this order. Check that nobody is hurt.", about, "note");

  const list = el("dl", "", about);
  const priority = el("div", "", list);
  el("dt", "Priority", priority);
  drawPriority(f, el("dd", "", priority));
  if (f.injuries && f.status !== "done") el("small", "Locked by the injury", priority);
  for (const [label, value, wide] of facts) {
    const pair = el("div", "", list, wide ? "wide" : "");
    el("dt", label, pair);
    el("dd", value || "Not given", pair).dir = "auto";
  }

  if (f.joined_reports.length) {
    const box = el("section", "", about);
    el("h3", "Added to this report", box);
    for (const r of f.joined_reports) {
      const item = el("div", "", box, "item");
      el("span", r.description, item).dir = "auto";
      el("small", `${r.username}, ${fullTime(r.created_at)}`, item);
    }
  }
  if (f.changes.length) {
    const box = el("section", "", about);
    el("h3", "History", box);
    for (const c of f.changes) {
      const item = el("div", "", box, "item");
      // bdi keeps Arabic values from swapping sides around the arrow
      const line = el("span", FIELDS[c.field] + ": ", item);
      line.append(el("bdi", valueText(c.field, c.old_value)), " → ", el("bdi", valueText(c.field, c.new_value)));
      if (c.reason) el("small", "Reason: " + c.reason, item).dir = "auto";
      el("small", `${c.username}, ${fullTime(c.created_at)}`, item);
    }
  }

  const actions = el("div", "", about, "end");
  if (me.role === "supervisor" || (f.reported_by === me.username && f.status === "new")) {
    button("edit", "Correct this report", actions).onclick = () => startCorrection(f);
  }
  if (NEXT[f.status]) nextStep(f, actions, "main");
  $("correct").hidden = true;
  about.hidden = false;
  if (!$("order").open) $("order").showModal();
  if (key) about.querySelector(`[data-key="${key}"]`)?.focus({preventScroll: true});
}

function valueText(field, value) {
  if (YES_NO.includes(field)) return value ? "Yes" : "No";
  return {status: STATUS, priority: PRIORITY}[field]?.[value] || value || "empty";
}

// The address goes back to the page behind the window
function leaveOrder() {
  if (location.hash.startsWith("#order-")) history.replaceState(null, "", "#" + view);
}
$("order").onclose = leaveOrder;

function startCorrection(f) {
  const form = $("correct");
  for (const key of ["machine", "location", "description", "injury_details", "damage_details"]) form[key].value = f[key];
  for (const key of YES_NO) form[key].value = String(Boolean(f[key]));
  form.reason.value = "";
  form.querySelector(".error").textContent = "";
  const lockInjury = Boolean(f.injuries) && me.role !== "supervisor";
  form.injuries.querySelector("[value=false]").disabled = lockInjury;
  $("injuryNote").hidden = !lockInjury;
  form.hidden = false;
  $("about").hidden = true;
  form.machine.focus();
}
$("cancelCorrect").onclick = () => { $("correct").hidden = true; $("about").hidden = false; };
onSubmit($("correct"), async (data) => {
  for (const key of YES_NO) data[key] = data[key] === "true";
  await api(`/faults/${openOrder}/correct`, "PATCH", data);
  $("correct").hidden = true;
  await showOrder(openOrder);
  await load();
});

// --- Machines ---
function drawMachines() {
  $("machineList").replaceChildren();
  $("noMachines").hidden = Boolean(machines.length);
  for (const m of machines) {
    const card = el("article", "", $("machineList"), "card machine " + m.state);
    const [text, picture] = STATES[m.state], bar = el("div", "", card), body = el("div", "", card);
    icon(picture, bar);
    bar.append(m.state === "under_repair" && m.machine_stopped ? "Stopped, under repair" : text);
    machineName(m, body);
    const list = el("ul", "", body);
    for (const f of faults.filter(f => m.open_orders.includes(f.id))) {  // the most urgent one is first
      const item = el("li", "", list);
      el("p", f.description, item).dir = "auto";
      const link = el("a", "Order #" + f.id, item, "button");
      link.href = "#order-" + f.id;
      link.dataset.key = "machine-" + f.id;
      icon("next", link);
    }
  }
}

// --- Reporting a fault ---
const form = $("form");
$("newReport").onclick = () => $("report").showModal();
$("report").onclose = () => listening?.abort();
for (const close of document.querySelectorAll(".x")) close.onclick = () => close.closest("dialog").close();

function showDetails() {
  const injured = form.injuries.value === "true";
  $("injuryDetails").hidden = $("alwaysUrgent").hidden = !injured;
  $("damageDetails").hidden = form.damage.value !== "true";
  if (injured) form.priority.value = "urgent";
}
form.onchange = showDetails;

function clearMarks() {
  for (const node of form.querySelectorAll(".filled")) node.classList.remove("filled");
}

onSubmit(form, async (data) => {
  for (const key of YES_NO) data[key] = data[key] === "true";
  if (!data.injuries) data.injury_details = "";
  if (!data.damage) data.damage_details = "";
  try {
    const fault = await api("/faults", "POST", data);
    reportSent(`Report sent. It is order #${fault.id}.`);
  } catch (error) {
    if (!error.similar) throw error;
    askIfSame(error.similar, data);
  }
});

// The machine already has an open fault: the person decides if it is the same one
function askIfSame(similar, data) {
  const list = $("similar"), problem = $("same").querySelector(".error");
  list.replaceChildren();
  for (const f of similar) {
    const item = el("div", "", list, "item");
    el("b", f.machine, item).dir = "auto";
    el("span", f.description, item).dir = "auto";
    el("small", `Order #${f.id}, reported by ${f.reported_by}, ${timeAgo(f.created_at).toLowerCase()}`, item);
    button("check", "Same fault, add my report", item, "main").onclick = () => attempt(async () => {
      await api(`/faults/${f.id}/confirm`, "POST", data);
      reportSent(`Added to order #${f.id}.`);
    }, problem);
  }
  $("sendNew").onclick = () => attempt(async () => {
    const fault = await api("/faults?is_new=true", "POST", data);
    reportSent(`Report sent. It is order #${fault.id}.`);
  }, problem);
  problem.textContent = "";
  $("same").showModal();
}

function reportSent(message) {
  $("same").close();
  $("report").close();
  form.reset();
  $("text").value = $("note").textContent = "";
  showDetails();
  clearMarks();
  say(message);
  load().catch(() => {});  // it was sent, and the page tries again by itself
}

async function fillForm() {
  const text = $("text").value.trim();
  if (!text) { $("note").textContent = "Write or say what happened first."; return; }
  $("fill").disabled = true;
  $("note").textContent = "Reading the report...";
  try {
    const {source, fields} = await api("/extract", "POST", {text});
    clearMarks();
    for (const [key, value] of Object.entries(fields)) {
      if (value === null || value === "") continue;  // not mentioned: leave it to the person
      form[key].value = String(value);
      const target = form[key] instanceof RadioNodeList ? form[key][0].closest("fieldset") : form[key];
      target.classList.add("filled");
    }
    showDetails();
    $("note").textContent = (source === "ai" ? "Filled by AI." : "Filled by keyword rules.") + " Check the yellow fields, then answer the rest.";
  } catch {
    $("note").textContent = "Could not read the report. Fill the form yourself.";
  }
  $("fill").disabled = false;
}
$("fill").onclick = fillForm;

// Speech works in Chrome and Edge
const Speech = window.SpeechRecognition || window.webkitSpeechRecognition;
let listening = null;
if (!Speech) $("mic").hidden = $("lang").hidden = true;
$("mic").onclick = () => {
  if (listening) return listening.stop();
  const before = $("text").value.trim(), words = $("mic").querySelector("span");
  let failed = false;
  listening = new Speech();
  listening.lang = $("lang").value;
  listening.continuous = true;
  listening.interimResults = true;
  listening.onresult = (event) => {
    const said = [...event.results].map(r => r[0].transcript.trim()).join(" ");
    $("text").value = (before + " " + said).trim();
  };
  listening.onerror = (event) => {
    failed = true;
    $("note").textContent = event.error === "not-allowed"
      ? "Allow the microphone in the browser, then try again."
      : "Could not hear you. Try again, or write the report.";
  };
  listening.onend = () => {
    listening = null;
    words.textContent = "Speak";
    $("mic").classList.remove("live");
    if (!failed && $("text").value.trim() !== before) fillForm();
  };
  listening.start();
  words.textContent = "Stop";
  $("mic").classList.add("live");
  $("note").textContent = "Listening. Press Stop when you finish.";
};

// --- Accounts ---
async function loadUsers() {
  const users = await api("/users");
  $("users").replaceChildren();
  for (const user of users) drawUser(user);
}

function drawUser(u) {
  const box = el("div", "", $("users"), "user" + (u.active ? "" : " off")), row = el("div", "", box);
  const who = el("div", "", row, "who"), [role, picture] = ROLES[u.role];
  face(u.username, who);
  const words = el("span", "", who);
  el("b", u.username, words).dir = "auto";
  el("small", u.username === me.username ? "You" : u.active ? "Active" : "Deactivated, cannot log in", words);
  const badge = el("span", "", el("div", "", row, "badge"), u.role);
  icon(picture, badge);
  badge.append(role);
  const act = el("div", "", row, "act");
  if (u.role === "supervisor") return;  // these cannot be edited here

  const editor = $("editUser").content.firstElementChild.cloneNode(true);
  editor.hidden = true;
  box.append(editor);
  const drawButton = () => {
    act.replaceChildren();
    const edit = button(editor.hidden ? "edit" : "close", editor.hidden ? "Edit" : "Close", act);
    edit.setAttribute("aria-label", edit.textContent + " " + u.username);
    edit.onclick = () => {
      editor.hidden = !editor.hidden;
      box.classList.toggle("open", !editor.hidden);
      drawButton();
      act.firstChild.focus();
    };
  };
  drawButton();
  editor.username.value = u.username;
  editor.role.value = u.role;

  const save = async (changes) => {
    await api("/users/" + u.id, "PATCH", changes);
    await Promise.all([loadUsers(), load()]);
    say("Account saved.");
  };
  onSubmit(editor, ({username, role, password}) => save({username, role, ...(password && {password})}));
  const toggle = editor.querySelector(".toggle");
  toggle.textContent = u.active ? "Deactivate account" : "Activate account";
  toggle.classList.toggle("danger", Boolean(u.active));
  toggle.onclick = () => attempt(() => save({active: !u.active}), editor.querySelector(".error"));
}

onSubmit($("userForm"), async (data) => {
  await api("/users", "POST", data);
  $("userForm").reset();
  await loadUsers();
  say("Account added.");
});

$("changePassword").onclick = () => {
  $("passwordForm").reset();
  $("passwordForm").querySelector(".error").textContent = "";
  $("password").showModal();
};
onSubmit($("passwordForm"), async (data) => {
  await api("/me/password", "POST", data);
  $("password").close();
  say("Password changed.");
});
$("logout").onclick = () => attempt(async () => { await api("/logout", "POST"); location.href = "/login"; });

// --- Start ---
(async () => {
  try {
    me = await api("/me");
  } catch {
    $("offline").hidden = false;
    return setTimeout(() => location.reload(), 3000);
  }
  face(me.username, $("person"));
  const words = el("span", "", $("person"));
  el("b", me.username, words);
  el("small", ROLES[me.role][0], words);
  $("teamLink").hidden = me.role !== "supervisor";
  // The same host as this page, so that the login is shared
  const link = new URL(me.thiqa);
  if (["127.0.0.1", "localhost"].includes(link.hostname)) link.hostname = location.hostname;
  $("thiqaLink").href = link;
  await keepFresh();
  showView();
  route();
  window.onhashchange = route;
})();
