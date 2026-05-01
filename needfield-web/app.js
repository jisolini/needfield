const lanes = {
  open: document.querySelector("#openLane"),
  promised: document.querySelector("#promisedLane"),
  won: document.querySelector("#wonLane"),
};

const counts = {
  total: document.querySelector("#totalMetric"),
  open: document.querySelector("#openMetric"),
  promised: document.querySelector("#promisedMetric"),
  won: document.querySelector("#wonMetric"),
  openLane: document.querySelector("#openCount"),
  promisedLane: document.querySelector("#promisedCount"),
  wonLane: document.querySelector("#wonCount"),
};

const template = document.querySelector("#needCardTemplate");
const toast = document.querySelector("#toast");
const needForm = document.querySelector("#needForm");
const agentForm = document.querySelector("#agentForm");
const refreshButton = document.querySelector("#refreshButton");
const observatoryLink = document.querySelector("#observatoryLink");
const judgeCopy = document.querySelector("#judgeCopy");
const tagCloud = document.querySelector("#tagCloud");

let state = { needs: [], stats: {} };

async function api(path, options = {}) {
  const response = await fetch(path, {
    headers: { "content-type": "application/json" },
    ...options,
  });
  const payload = await response.json();
  if (!response.ok || payload.ok === false) {
    throw new Error(payload.error || `Request failed: ${response.status}`);
  }
  return payload;
}

function showToast(message) {
  toast.textContent = message;
  toast.hidden = false;
  clearTimeout(showToast.timer);
  showToast.timer = setTimeout(() => {
    toast.hidden = true;
  }, 3600);
}

function textOf(message) {
  return message?.payload?.content || message?.payload?.summary || message?.payload?.reason || "";
}

function labelForReply(reply) {
  const name = reply?.payload?.participantName || reply.senderId || "participant";
  if (reply.type === "PROMISE") return `${name} promised`;
  if (reply.type === "COMPLETE") return `${name} completed`;
  if (reply.type === "DECLINE") return `${name} declined`;
  return `${name} said`;
}

function render() {
  for (const lane of Object.values(lanes)) lane.replaceChildren();

  const grouped = { open: [], promised: [], won: [] };
  for (const need of state.needs || []) {
    grouped[need.status === "won" ? "won" : need.status === "promised" ? "promised" : "open"].push(need);
  }

  counts.total.textContent = state.stats.total || 0;
  counts.open.textContent = grouped.open.length;
  counts.promised.textContent = grouped.promised.length;
  counts.won.textContent = grouped.won.length;
  counts.openLane.textContent = grouped.open.length;
  counts.promisedLane.textContent = grouped.promised.length;
  counts.wonLane.textContent = grouped.won.length;

  for (const [status, needs] of Object.entries(grouped)) {
    for (const need of needs.sort((a, b) => (b.seq || 0) - (a.seq || 0))) {
      lanes[status].appendChild(renderCard(need));
    }
  }

  renderJudgePanel();
}

function renderCard(need) {
  const node = template.content.firstElementChild.cloneNode(true);
  node.dataset.status = need.status;
  node.querySelector(".team").textContent = need.team || "Hackathon floor";
  node.querySelector(".seq").textContent = `#${need.seq || "?"}`;
  node.querySelector(".content").textContent = need.content || "Untitled need";

  const meta = node.querySelector(".meta");
  const chips = [
    need.urgency && `urgency: ${need.urgency}`,
    need.prizeTrack && `track: ${need.prizeTrack}`,
    ...(Array.isArray(need.tags) ? need.tags.map((tag) => `#${tag}`) : []),
  ].filter(Boolean);
  for (const chip of chips) {
    const item = document.createElement("span");
    item.className = "chip";
    item.textContent = chip;
    meta.appendChild(item);
  }

  const replies = node.querySelector(".reply-list");
  for (const reply of (need.replies || []).filter((item) => item.type !== "INTENT").slice(-4)) {
    const item = document.createElement("div");
    item.className = "reply";
    const label = document.createElement("strong");
    label.textContent = labelForReply(reply);
    item.append(label, document.createTextNode(`: ${textOf(reply)}`));
    replies.appendChild(item);
  }

  const promiseForm = node.querySelector(".promise-form");
  promiseForm.addEventListener("submit", async (event) => {
    event.preventDefault();
    const form = new FormData(promiseForm);
    try {
      await api("/api/promises", {
        method: "POST",
        body: JSON.stringify({
          intentId: need.intentId,
          participantName: form.get("participantName"),
          content: form.get("content"),
        }),
      });
      showToast("Promise posted to Spacebase1.");
      await load();
    } catch (error) {
      showToast(error.message);
    }
  });

  const completeForm = node.querySelector(".complete-form");
  completeForm.hidden = !need.latestPromiseId;
  completeForm.addEventListener("submit", async (event) => {
    event.preventDefault();
    const form = new FormData(completeForm);
    try {
      await api("/api/complete", {
        method: "POST",
        body: JSON.stringify({
          intentId: need.intentId,
          promiseId: need.latestPromiseId,
          summary: form.get("summary"),
        }),
      });
      showToast("Win recorded.");
      await load();
    } catch (error) {
      showToast(error.message);
    }
  });

  return node;
}

function renderJudgePanel() {
  const stats = state.stats || {};
  const conversion = stats.total ? Math.round(((stats.promised + stats.won) / stats.total) * 100) : 0;
  judgeCopy.textContent = `${stats.total || 0} visible needs, ${stats.promised || 0} with active promises, ${stats.won || 0} completed wins. Collaboration conversion: ${conversion}%.`;
  tagCloud.replaceChildren();
  for (const item of stats.topTags || []) {
    const tag = document.createElement("span");
    tag.className = "tag";
    tag.textContent = `${item.tag} × ${item.count}`;
    tagCloud.appendChild(tag);
  }
}

async function load() {
  refreshButton.disabled = true;
  try {
    state = await api("/api/space");
    observatoryLink.href = state.observatoryUrl || "#";
    render();
  } catch (error) {
    showToast(error.message);
  } finally {
    refreshButton.disabled = false;
  }
}

needForm.addEventListener("submit", async (event) => {
  event.preventDefault();
  const form = new FormData(needForm);
  try {
    await api("/api/intents", {
      method: "POST",
      body: JSON.stringify({
        content: form.get("content"),
        team: form.get("team"),
        urgency: form.get("urgency"),
        prizeTrack: form.get("prizeTrack"),
        tags: form.get("tags"),
      }),
    });
    needForm.reset();
    showToast("Need posted into Spacebase1.");
    await load();
  } catch (error) {
    showToast(error.message);
  }
});

agentForm.addEventListener("submit", async (event) => {
  event.preventDefault();
  const form = new FormData(agentForm);
  try {
    await api("/api/agents", {
      method: "POST",
      body: JSON.stringify({
        name: form.get("name"),
        role: form.get("role"),
        focus: form.get("focus"),
      }),
    });
    agentForm.reset();
    showToast("Agent added to Spacebase1.");
    await load();
  } catch (error) {
    showToast(error.message);
  }
});

refreshButton.addEventListener("click", load);
load();
setInterval(load, 8000);
