"use strict";

for (const form of document.querySelectorAll("form[data-confirm]")) {
  form.addEventListener("submit", event => {
    if (!window.confirm(form.dataset.confirm)) event.preventDefault();
  });
}

for (const time of document.querySelectorAll("time[datetime]")) {
  const date = new Date(time.dateTime);
  if (!Number.isNaN(date.getTime())) {
    time.title = time.textContent;
    time.textContent = date.toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" });
  }
}

const composer = document.querySelector("#composer");
if (composer) {
  const { text, when, offset_minutes } = composer.elements;
  const count = document.querySelector("#char-count");
  const preview = document.querySelector("#draft-preview");
  const segmenter = Intl.Segmenter && new Intl.Segmenter(undefined, { granularity: "grapheme" });
  document.querySelector("#composer-preview").hidden = false;
  document.querySelector("#time-zone").textContent = Intl.DateTimeFormat().resolvedOptions().timeZone;
  const update = () => {
    const value = text.value.trim();
    const size = segmenter ? Array.from(segmenter.segment(value)).length : Array.from(value).length;
    preview.textContent = value || "Start typing to preview your post.";
    preview.classList.toggle("muted", !value);
    count.textContent = size + " / 300";
    count.classList.toggle("error", size > 300 || new TextEncoder().encode(value).length > 3000);
  };
  text.addEventListener("input", update);
  update();
  when.addEventListener("input", () => when.setCustomValidity(""));
  composer.addEventListener("submit", event => {
    if (event.submitter?.value === "schedule") {
      const date = new Date(when.value);
      const pad = n => String(n).padStart(2, "0");
      const localTime = date.getFullYear() + "-" + pad(date.getMonth() + 1) + "-" +
        pad(date.getDate()) + "T" + pad(date.getHours()) + ":" + pad(date.getMinutes());
      if (!when.value || localTime !== when.value || date.getTime() <= Date.now()) {
        event.preventDefault();
        when.setCustomValidity("Choose a valid future date and time in your time zone.");
        when.reportValidity();
        return;
      }
      // Use the offset on the selected date, including daylight saving changes.
      offset_minutes.value = date.getTimezoneOffset();
    }
    if (event.submitter?.value === "now" && when.value &&
        !window.confirm("Post immediately and ignore the scheduled time?")) {
      event.preventDefault();
    }
  });
}

const addFeed = document.querySelector("#add-feed");
if (addFeed) {
  const { source_id, url } = addFeed.elements;
  const showSource = () => {
    document.querySelector("#new-source").hidden = Boolean(source_id?.value);
  };
  source_id?.addEventListener("change", showSource);
  showSource();
  for (const button of document.querySelectorAll("[data-feed]")) {
    button.addEventListener("click", () => {
      if (source_id) source_id.value = "";
      showSource();
      url.value = button.dataset.feed;
      addFeed.elements.namedItem("name").value = button.dataset.name;
      url.focus();
    });
  }
}

const feed = document.querySelector("#feed-editor");
if (feed) {
  const picker = document.querySelector("#template-list");
  const template = feed.elements.template;
  const enable = document.querySelector(".sticky form button");
  document.querySelector("#template-picker").hidden = false;
  document.querySelector("#preview-button").hidden = true;
  let timer;
  let request;
  function showPreview(sample) {
    const error = document.querySelector("#preview-error");
    error.hidden = !sample.error;
    error.textContent = sample.error || "";
    document.querySelector("#preview-text").textContent = sample.text || sample.title || "";
    document.querySelector("#preview-count").textContent = sample.count ? sample.count + " / 300" : "";
    document.querySelector("#preview-reason").textContent = sample.reason
      ? "Filtered · " + sample.reason : sample.error ? "" : "Passes the topic and keyword filters.";
    document.querySelector("#preview-card").hidden = sample.card === "link" || !sample.url;
    const logo = document.querySelector("#preview-logo");
    if (logo) logo.hidden = sample.card !== "logo";
  }
  const refresh = () => {
    if (enable && !enable.classList.contains("danger")) {
      enable.disabled = true;
      enable.textContent = "Save changes first";
    }
    clearTimeout(timer);
    request?.abort();
    timer = setTimeout(async () => {
      request = new AbortController();
      const body = new FormData(feed);
      body.set("intent", "live");
      try {
        const result = await fetch(feed.action, { method: "POST", body, signal: request.signal });
        if (!result.ok) throw new Error();
        showPreview(await result.json());
      } catch (error) {
        if (error.name !== "AbortError") showPreview({ error: "Could not refresh the preview. Reload and try again." });
      }
    }, 250);
  };
  picker.addEventListener("change", () => {
    if (picker.value) template.value = picker.value;
    refresh();
  });
  template.addEventListener("input", () => {
    picker.value = Array.from(picker.options).some(option => option.value === template.value)
      ? template.value : "";
  });
  feed.addEventListener("input", refresh);
}

const repost = document.querySelector("#repost-editor");
if (repost) {
  const start = document.querySelector(".strip form button.primary");
  const changed = () => {
    if (start) {
      start.disabled = true;
      start.textContent = "Save changes first";
    }
  };
  repost.addEventListener("input", changed);
  document.querySelector("[data-repost]")?.addEventListener("click", event => {
    repost.elements.uri.value = event.currentTarget.dataset.repost;
    repost.elements.uri.focus();
    changed();
  });
}

// Block double clicks without disabling the clicked button, whose value
// distinguishes a harmless draft save from an explicit request to publish.
document.addEventListener("submit", event => {
  if (event.defaultPrevented) return;
  const form = event.target;
  if (form.getAttribute("aria-busy") === "true") event.preventDefault();
  else form.setAttribute("aria-busy", "true");
});
window.addEventListener("pageshow", () => {
  for (const form of document.querySelectorAll("form[aria-busy]")) form.removeAttribute("aria-busy");
});
