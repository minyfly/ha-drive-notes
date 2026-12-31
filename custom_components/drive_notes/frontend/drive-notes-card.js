/**
 * Drive Notes card: shows and edits one note. Loaded by the integration, no build step.
 *
 * Note text goes straight to HA's markdown element, never into a Markdown card's
 * `content` option: HA would run any templates in it.
 */

const CARD = "drive-notes-card";
const DOMAIN = "drive_notes";
const MARKDOWN = "ha-markdown";
const MARKDOWN_TIMEOUT = 10_000;
const CLOCK_INTERVAL = 30_000;
const REPLY_TIMEOUT = 60_000;
const DRAFT_PREFIX = "drive-notes-draft:";
const DRAFT_EVENT = "drive-notes-draft-changed";
// Marks the history entry that lets the back button close the editor.
const HISTORY_MARK = "driveNotesEditor";
const UNITS = [
  [31_536_000, "year"],
  [2_592_000, "month"],
  [86_400, "day"],
  [3600, "hour"],
  [60, "minute"],
];

const STYLES = `
  ha-card {
    display: flex;
    flex-direction: column;
    height: 100%;
    overflow: hidden;
    box-sizing: border-box;
    padding-bottom: 12px;
  }
  [hidden] { display: none !important; }
  .title {
    padding: 16px 16px 8px;
    color: var(--ha-card-header-color, var(--primary-text-color));
    font-family: var(--ha-card-header-font-family, inherit);
    font-size: var(--ha-card-header-font-size, var(--ha-font-size-2xl, 24px));
    font-weight: var(--ha-font-weight-normal, 400);
    line-height: 1.3;
    margin: 0;
    overflow-wrap: anywhere;
  }
  .body {
    flex: 1 1 auto;
    min-height: 0;
    overflow-y: auto;
    padding: 8px 16px 4px;
    overflow-wrap: anywhere;
  }
  .title[hidden] ~ .body { padding-top: 16px; }
  .status {
    --status-color: var(--warning-color, #ffa600);
    margin: 8px 16px 4px;
    padding: 8px 12px;
    border-inline-start: 4px solid var(--status-color);
    border-radius: 4px;
    background: color-mix(in srgb, var(--status-color) 12%, transparent);
    color: var(--primary-text-color);
    overflow-wrap: anywhere;
  }
  .status.error { --status-color: var(--error-color, #db4437); }
  .title[hidden] ~ .status { margin-top: 16px; }
  .updated {
    padding: 4px 16px 0;
    color: var(--secondary-text-color);
    font-size: var(--ha-font-size-s, 12px);
  }
  .plain { white-space: pre-wrap; }
  .draft {
    margin: 8px 16px 4px;
    color: var(--primary-text-color);
    font-weight: var(--ha-font-weight-medium, 500);
  }
  .footer {
    display: flex;
    align-items: center;
    justify-content: space-between;
    min-height: 24px;
  }
  .edit {
    margin-inline: auto 8px;
    padding: 8px 12px;
    border: 0;
    border-radius: 8px;
    background: none;
    color: var(--primary-color, #03a9f4);
    font: inherit;
    font-weight: var(--ha-font-weight-medium, 500);
    cursor: pointer;
  }
  .edit:hover { background: color-mix(in srgb, currentColor 10%, transparent); }
  .edit:focus-visible { outline: 2px solid currentColor; }
`;

// 16px text is the smallest that iOS doesn't zoom in on.
const EDITOR_STYLES = `
  [hidden] { display: none !important; }
  dialog {
    position: fixed;
    inset: auto;
    top: var(--visible-top, 0);
    left: 0;
    width: 100%;
    max-width: none;
    height: var(--visible-height, 100%);
    max-height: none;
    margin: 0;
    padding: 0;
    border: 0;
    background: none;
    overflow: hidden;
    color: var(--primary-text-color, #212121);
    font-family: var(--ha-font-family-body, Roboto, sans-serif);
    font-size: 16px;
    line-height: 1.5;
  }
  dialog[open] { display: grid; place-items: center; }
  dialog::backdrop { background: rgb(0 0 0 / 60%); }
  .panel {
    display: flex;
    flex-direction: column;
    gap: 12px;
    box-sizing: border-box;
    width: min(760px, 100% - 48px);
    height: min(800px, 100% - 48px);
    padding: 16px;
    border-radius: var(--ha-card-border-radius, 12px);
    background: var(--card-background-color, #fff);
  }
  @media (max-width: 600px), (max-height: 500px) {
    .panel {
      width: 100%;
      height: 100%;
      border-radius: 0;
      padding:
        max(8px, env(safe-area-inset-top), var(--safe-area-inset-top, 0px))
        max(12px, env(safe-area-inset-right), var(--safe-area-inset-right, 0px))
        max(12px, env(safe-area-inset-bottom), var(--safe-area-inset-bottom, 0px))
        max(12px, env(safe-area-inset-left), var(--safe-area-inset-left, 0px));
    }
  }
  .header, .buttons { display: flex; align-items: center; gap: 8px; }
  .buttons { flex-wrap: wrap; justify-content: flex-end; }
  h2 {
    flex: 1;
    min-width: 0;
    margin: 0;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
    text-align: center;
    font-size: 18px;
    font-weight: 500;
  }
  h3 { margin: 0 0 4px; font-size: 14px; font-weight: 500; }
  button {
    min-height: 44px;
    padding: 0 16px;
    border: 1px solid var(--primary-color, #03a9f4);
    border-radius: 22px;
    background: none;
    color: var(--primary-color, #03a9f4);
    font: inherit;
    font-weight: 500;
    cursor: pointer;
  }
  button.main {
    background: var(--primary-color, #03a9f4);
    color: var(--text-primary-color, #fff);
  }
  button.danger {
    border-color: var(--error-color, #db4437);
    color: var(--error-color, #db4437);
  }
  button:disabled { opacity: 0.45; cursor: default; }
  button:focus-visible { outline: 2px solid var(--primary-text-color); outline-offset: 2px; }
  .message, .confirm {
    --note-color: var(--info-color, #039be5);
    padding: 8px 12px;
    border-inline-start: 4px solid var(--note-color);
    border-radius: 4px;
    background: color-mix(in srgb, var(--note-color) 12%, transparent);
    overflow-wrap: anywhere;
  }
  .message.error { --note-color: var(--error-color, #db4437); }
  .confirm { --note-color: var(--warning-color, #ffa600); }
  .confirm .buttons { margin-top: 8px; }
  textarea {
    flex: 1;
    display: block;
    box-sizing: border-box;
    width: 100%;
    min-height: 0;
    margin: 0;
    padding: 12px;
    border: 1px solid var(--divider-color, #ccc);
    border-radius: 8px;
    background: var(--primary-background-color, #fafafa);
    color: inherit;
    font: 16px/1.5 var(--ha-font-family-code, ui-monospace, monospace);
    resize: none;
    overscroll-behavior: contain;
  }
  textarea:focus { outline: 2px solid var(--primary-color, #03a9f4); outline-offset: -1px; }
  .conflict { flex: 1; min-height: 0; display: flex; flex-direction: column; gap: 12px; }
  .versions { flex: 1; min-height: 0; display: flex; gap: 12px; }
  .versions > div { flex: 1; min-width: 0; min-height: 0; display: flex; flex-direction: column; }
  @media (max-width: 600px) { .versions { flex-direction: column; } }
`;

/** Text as a text box returns it. */
const plainBreaks = (text) => text.replace(/\r\n?/g, "\n");

/**
 * Unsaved text, kept by the browser until it is saved or discarded:
 * `text`, the `original` it started from with its `base` checksum, and earlier
 * texts that were `sent` without getting an answer.
 */
const drafts = {
  get(entity) {
    try {
      const draft = JSON.parse(localStorage.getItem(DRAFT_PREFIX + entity));
      return typeof draft?.text === "string" && typeof draft.base === "string"
        ? { original: "", sent: [], ...draft }
        : null;
    } catch {
      return null;
    }
  },
  /** Returns false if the browser refuses to store it. */
  set(entity, draft) {
    try {
      localStorage.setItem(DRAFT_PREFIX + entity, JSON.stringify(draft));
      return true;
    } catch {
      return false;
    }
  },
  clear(entity) {
    try {
      localStorage.removeItem(DRAFT_PREFIX + entity);
    } catch {
      // Then nothing was stored either.
    }
  },
};

/** The full-screen editor. Sits outside the card, so dashboard updates can't touch it. */
class NoteEditor {
  static #current;
  // Settles when the history entry of the last editor is gone.
  static #leaving;

  static async open(hass, entity, title) {
    await NoteEditor.#leaving;
    NoteEditor.#current ??= new NoteEditor(hass, entity, title);
  }

  #hass;
  #entity;
  #draft;
  #conflict;
  #question;
  #busy = false;
  #closed = false;
  #canStore = true;
  #historyMark = `${Date.now()}-${Math.random()}`;
  #host = document.createElement("div");
  #parts = {};

  constructor(hass, entity, title) {
    this.#hass = hass;
    this.#entity = entity;
    this.#build(title);
    document.body.append(this.#host);
    this.#parts.dialog.showModal();
    this.#fitToScreen();
    window.visualViewport?.addEventListener("resize", this.#fitToScreen);
    window.visualViewport?.addEventListener("scroll", this.#fitToScreen);
    // A reload while editing leaves an entry behind. Adding another one would make
    // the back button need two presses.
    const isLeftOver = Boolean(history.state?.[HISTORY_MARK]);
    history[isLeftOver ? "replaceState" : "pushState"](
      { [HISTORY_MARK]: this.#historyMark },
      "",
    );
    window.addEventListener("popstate", this.#onBack);

    this.#draft = drafts.get(entity);
    if (this.#draft) this.#startTyping();
    else this.#load();
  }

  #build(title) {
    const parts = this.#parts;
    const make = (parent, tag, name, text = "") => {
      const element = document.createElement(tag);
      element.className = name;
      element.textContent = text;
      parent.append(element);
      parts[name.split(" ").pop()] = element;
      return element;
    };
    const button = (parent, name, text, action) => {
      const element = make(parent, "button", name, text);
      element.type = "button";
      element.addEventListener("click", action);
    };

    const root = this.#host.attachShadow({ mode: "open" });
    const style = document.createElement("style");
    style.textContent = EDITOR_STYLES;
    root.append(style);
    const dialog = make(root, "dialog", "dialog");
    const panel = make(dialog, "div", "panel");

    const header = make(panel, "div", "header");
    button(header, "cancel", "Cancel", () => this.#cancel());
    make(header, "h2", "heading", title).id = "heading";
    dialog.setAttribute("aria-labelledby", "heading");
    button(header, "main retry", "Try again", () => this.#load());
    button(header, "main save", "Save", () => this.#save());

    make(panel, "div", "message").setAttribute("role", "alert");
    const confirm = make(panel, "div", "confirm");
    confirm.setAttribute("role", "alert");
    make(confirm, "div", "question");
    const answers = make(confirm, "div", "buttons");
    button(answers, "no", "", () => this.#ask(null));
    button(answers, "danger yes", "", () => this.#question?.action());

    const text = make(panel, "textarea", "text");
    text.setAttribute("aria-labelledby", "heading");
    text.addEventListener("input", () => this.#typed());

    const conflict = make(panel, "div", "conflict");
    const versions = make(conflict, "div", "versions");
    for (const [name, label] of [
      ["mine", "Your text"],
      ["latest", "In Google Drive now"],
    ]) {
      const version = make(versions, "div", "version");
      make(version, "h3", "label", label);
      const box = make(version, "textarea", name);
      box.readOnly = true;
      box.setAttribute("aria-label", label);
    }
    const choices = make(conflict, "div", "buttons");
    button(choices, "copy", "Copy my text", () => this.#copy());
    button(choices, "load", "Load latest", () => this.#askToLoadLatest());
    button(choices, "main overrule", "Save mine anyway", () => this.#overrule());

    // Escape, and the back button on some phones.
    dialog.addEventListener("cancel", (event) => {
      event.preventDefault();
      this.#cancel();
    });
    // The browser can also close it without asking. The draft stays stored.
    dialog.addEventListener("close", () => this.#close());
    // Keep letters away from HA's keyboard shortcuts.
    for (const type of ["keydown", "keypress", "keyup"])
      dialog.addEventListener(type, (event) => event.stopPropagation());
  }

  #render() {
    const parts = this.#parts;
    const isConflict = Boolean(this.#conflict);
    const isReady = Boolean(this.#draft);
    const isAsking = Boolean(this.#question);
    parts.text.hidden = isConflict;
    parts.text.disabled = !isReady;
    parts.text.readOnly = this.#busy;
    parts.conflict.hidden = !isConflict;
    parts.cancel.textContent = isConflict ? "Back" : "Cancel";
    parts.cancel.disabled = this.#busy && isReady;
    parts.retry.hidden = isReady;
    parts.retry.disabled = this.#busy;
    parts.save.hidden = !isReady || isConflict;
    parts.save.disabled = this.#busy || isAsking || !this.#isChanged();
    parts.save.textContent = this.#busy ? "Saving…" : "Save";
    for (const name of ["copy", "load", "overrule"])
      parts[name].disabled = this.#busy || isAsking;
    parts.confirm.hidden = !isAsking;
    if (isAsking) {
      parts.question.textContent = this.#question.text;
      parts.no.textContent = this.#question.no;
      parts.yes.textContent = this.#question.yes;
    }
  }

  #say(text, isError = false) {
    const { message } = this.#parts;
    message.textContent = text;
    message.hidden = !text;
    message.classList.toggle("error", isError);
  }

  #ask(question) {
    this.#question = question;
    this.#render();
    if (question) this.#parts.no.focus();
    else if (!this.#conflict) this.#parts.text.focus();
  }

  #isChanged() {
    return Boolean(this.#draft) && this.#draft.text !== this.#draft.original;
  }

  async #send(command, data = {}) {
    let timer;
    const timeout = new Promise((_, reject) => {
      timer = setTimeout(
        () => reject(new Error("Home Assistant didn't answer in time.")),
        REPLY_TIMEOUT,
      );
    });
    const type = `${DOMAIN}/note/${command}`;
    try {
      return await Promise.race([
        this.#hass.callWS({ type, entity_id: this.#entity, ...data }),
        timeout,
      ]);
    } catch (err) {
      // A lost connection is reported as a bare number.
      throw err?.message ? err : new Error("Can't connect to Home Assistant.");
    } finally {
      clearTimeout(timer);
    }
  }

  async #load() {
    this.#busy = true;
    this.#say("Getting the newest text…");
    this.#render();
    try {
      const note = await this.#send("get");
      if (this.#closed) return;
      this.#start(note);
    } catch (err) {
      if (this.#closed) return;
      this.#busy = false;
      this.#say(err.message, true);
      this.#render();
    }
  }

  /** Start from a version that is in Drive. */
  #start({ content, checksum }) {
    const text = plainBreaks(content);
    this.#draft = { text, original: text, base: checksum, sent: [] };
    this.#startTyping();
  }

  #startTyping() {
    this.#busy = false;
    this.#conflict = undefined;
    this.#question = undefined;
    this.#parts.text.value = this.#draft.text;
    this.#say("");
    this.#render();
    this.#parts.text.focus();
  }

  #typed() {
    this.#draft.text = this.#parts.text.value;
    this.#store();
    this.#render();
  }

  #store() {
    if (!this.#isChanged() && !this.#draft.sent.length) {
      drafts.clear(this.#entity);
    } else if (!drafts.set(this.#entity, this.#draft) && this.#canStore) {
      this.#canStore = false;
      this.#say(
        "This browser can't keep a copy of your text. Save before you leave this page.",
        true,
      );
    }
  }

  async #save(mayRepeat = true) {
    const draft = this.#draft;
    const { text, base } = draft;
    const before = draft.sent;
    // Stored first: the text may arrive even if the answer doesn't.
    draft.sent = [...before.filter((sent) => sent !== text), text].slice(-3);
    this.#store();
    this.#busy = true;
    this.#say("");
    this.#render();

    let reply;
    try {
      reply = await this.#send("save", { content: text, base_checksum: base });
    } catch (err) {
      if (this.#closed) return;
      this.#busy = false;
      this.#say(`${err.message} Your text is not saved yet, but it is kept here.`, true);
      this.#render();
      return;
    }

    if (reply.result === "saved") {
      if (drafts.get(this.#entity)?.text === text) drafts.clear(this.#entity);
      if (this.#closed) window.dispatchEvent(new Event(DRAFT_EVENT));
      else this.#close();
      document.querySelector("home-assistant")?.dispatchEvent(
        new CustomEvent("hass-notification", {
          detail: { message: "Note saved" },
          bubbles: true,
          composed: true,
        }),
      );
      return;
    }

    if (this.#closed) return;
    const latest = plainBreaks(reply.content);
    if (mayRepeat && before.includes(latest)) {
      // The text in the way is our own earlier save, whose answer got lost.
      draft.original = latest;
      draft.base = reply.checksum;
      await this.#save(false);
      return;
    }
    draft.sent = [];
    this.#store();
    this.#busy = false;
    this.#conflict = { content: latest, checksum: reply.checksum, copied: false };
    this.#parts.mine.value = text;
    this.#parts.latest.value = latest;
    this.#parts.copy.textContent = "Copy my text";
    this.#say(
      "This note was changed in Google Drive while you were editing. Nothing has been overwritten.",
    );
    this.#render();
  }

  async #copy() {
    const { mine, copy } = this.#parts;
    let copied = false;
    try {
      // Only there on https and localhost.
      await navigator.clipboard.writeText(mine.value);
      copied = true;
    } catch {
      mine.focus();
      mine.setSelectionRange(0, mine.value.length);
      copied = document.execCommand("copy");
    }
    if (!this.#conflict) return;
    this.#conflict.copied = copied;
    copy.textContent = copied ? "Copied" : "Copy my text";
    if (!copied) {
      mine.focus();
      mine.setSelectionRange(0, mine.value.length);
      this.#say("Couldn't copy. Your text is selected, so you can copy it by hand.", true);
    }
  }

  #askToLoadLatest() {
    const action = () => {
      const latest = this.#conflict;
      drafts.clear(this.#entity);
      this.#start(latest);
    };
    if (this.#conflict.copied) action();
    else
      this.#ask({
        text: "This removes your text and starts again from the one in Google Drive.",
        no: "Keep my text",
        yes: "Remove my text",
        action,
      });
  }

  #overrule() {
    // Only valid for the version on screen. A newer one is a new conflict.
    this.#draft.base = this.#conflict.checksum;
    this.#save(false);
  }

  #cancel() {
    if (this.#question) this.#ask(null);
    else if (this.#busy && this.#draft) return;
    else if (this.#conflict) this.#startTyping();
    else if (this.#isChanged())
      this.#ask({
        text: "Discard your changes to this note?",
        no: "Keep editing",
        yes: "Discard",
        action: () => {
          drafts.clear(this.#entity);
          this.#close();
        },
      });
    else {
      drafts.clear(this.#entity);
      this.#close();
    }
  }

  #isOwnEntry() {
    return history.state?.[HISTORY_MARK] === this.#historyMark;
  }

  #onBack = () => {
    if (!this.#isOwnEntry()) this.#close();
  };

  /** Close without touching the stored draft. */
  #close() {
    if (this.#closed) return;
    this.#closed = true;
    NoteEditor.#current = undefined;
    window.visualViewport?.removeEventListener("resize", this.#fitToScreen);
    window.visualViewport?.removeEventListener("scroll", this.#fitToScreen);
    window.removeEventListener("popstate", this.#onBack);
    this.#parts.dialog.close();
    this.#host.remove();
    if (this.#isOwnEntry()) {
      NoteEditor.#leaving = new Promise((resolve) => {
        window.addEventListener("popstate", resolve, { once: true });
        setTimeout(resolve, 1000);
      });
      history.back();
    }
    window.dispatchEvent(new Event(DRAFT_EVENT));
  }

  /** Stay above the on-screen keyboard. */
  #fitToScreen = () => {
    const visible = window.visualViewport;
    if (!visible) return;
    const { style } = this.#parts.dialog;
    style.setProperty("--visible-top", `${visible.offsetTop}px`);
    style.setProperty("--visible-height", `${visible.height}px`);
  };
}

let markdownReady;

/** Load HA's markdown element. Resolves to false if HA no longer offers it. */
function loadMarkdown() {
  markdownReady ??= (async () => {
    if (customElements.get(MARKDOWN)) return true;
    try {
      // Creating a Markdown card makes HA load the element. The card is thrown away.
      const helpers = await window.loadCardHelpers();
      helpers.createCardElement({ type: "markdown", content: " " });
    } catch (err) {
      console.warn("Drive Notes: HA's card helpers didn't load", err);
    }
    let timer;
    const timeout = new Promise((resolve) => {
      timer = setTimeout(() => resolve(false), MARKDOWN_TIMEOUT);
    });
    const defined = customElements.whenDefined(MARKDOWN).then(() => true);
    const ready = await Promise.race([defined, timeout]);
    clearTimeout(timer);
    if (!ready) markdownReady = undefined;
    return ready;
  })();
  return markdownReady;
}

function updatedText(date, language, now = Date.now()) {
  const seconds = Math.max(0, Math.round((now - date.getTime()) / 1000));
  if (seconds < 60) return "Updated just now";
  const [length, unit] = UNITS.find(([length]) => seconds >= length);
  const value = Math.floor(seconds / length);
  const format = new Intl.RelativeTimeFormat(language, { style: "short" });
  return `Updated ${format.format(-value, unit)}`;
}

function isNote(hass, entityId) {
  return (
    entityId.startsWith("sensor.") &&
    hass.entities?.[entityId]?.platform === DOMAIN
  );
}

class DriveNotesCard extends HTMLElement {
  static getConfigForm() {
    return {
      schema: [
        {
          name: "entity",
          required: true,
          selector: {
            entity: { filter: { domain: "sensor", integration: DOMAIN } },
          },
        },
        { name: "title", selector: { text: {} } },
        { name: "show_updated", default: true, selector: { boolean: {} } },
        { name: "editable", default: true, selector: { boolean: {} } },
      ],
      computeLabel: (schema) =>
        ({
          entity: "Note",
          title: "Title (the note's name if empty)",
          show_updated: "Show when the note was last changed",
          editable: "Show the Edit button",
        })[schema.name],
    };
  }

  static getStubConfig(hass) {
    const entity = Object.keys(hass.states).find((id) => isNote(hass, id));
    return { entity: entity ?? "" };
  }

  #config;
  #hass;
  #state;
  #language;
  #content;
  #markdown;
  #plain;
  #parts;
  #clock;
  #onDraft = () => this.#renderEdit();

  setConfig(config) {
    if (typeof config?.entity !== "string" || !config.entity) {
      throw new Error("Choose a note");
    }
    if (!config.entity.startsWith("sensor.")) {
      throw new Error("The entity must be a Drive Notes sensor");
    }
    this.#config = config;
    this.#build();
    this.#render();
  }

  set hass(hass) {
    this.#hass = hass;
    // HA sets this on every state change anywhere, so skip what isn't ours.
    const state = hass.states[this.#config?.entity];
    const language = hass.locale?.language ?? hass.language;
    if (state === this.#state && language === this.#language && this.#content !== undefined)
      return;
    this.#render();
  }

  connectedCallback() {
    this.#clock = setInterval(() => this.#renderUpdated(), CLOCK_INTERVAL);
    window.addEventListener(DRAFT_EVENT, this.#onDraft);
    // Changes in other tabs.
    window.addEventListener("storage", this.#onDraft);
    this.#renderEdit();
    this.#renderUpdated();
  }

  disconnectedCallback() {
    clearInterval(this.#clock);
    window.removeEventListener(DRAFT_EVENT, this.#onDraft);
    window.removeEventListener("storage", this.#onDraft);
  }

  getCardSize() {
    const lines = (this.#content ?? "").split("\n").length;
    return Math.max(2, Math.round(lines / 2) + 1);
  }

  getGridOptions() {
    return { columns: 12, min_columns: 3, rows: "auto", min_rows: 2 };
  }

  #build() {
    if (this.#parts) return;
    const root = this.attachShadow({ mode: "open" });
    const style = document.createElement("style");
    style.textContent = STYLES;
    const card = document.createElement("ha-card");
    const part = (name, tag = "div", parent = card) => {
      const element = document.createElement(tag);
      element.className = name;
      parent.append(element);
      return element;
    };
    this.#parts = {
      title: part("title", "h2"),
      status: part("status"),
      body: part("body"),
      draft: part("draft"),
      footer: part("footer"),
    };
    this.#parts.updated = part("updated", "div", this.#parts.footer);
    this.#parts.edit = part("edit", "button", this.#parts.footer);
    this.#parts.edit.type = "button";
    this.#parts.edit.addEventListener("click", () => this.#edit());
    this.#parts.draft.textContent = "You have unsaved changes to this note.";
    this.#parts.status.setAttribute("role", "status");
    root.append(style, card);
  }

  #render() {
    if (!this.#config || !this.#hass) return;
    const { title, status, body } = this.#parts;
    const state = this.#hass.states[this.#config.entity];
    this.#state = state;
    this.#language = this.#hass.locale?.language ?? this.#hass.language;
    const note = state?.attributes ?? {};
    const isLoaded = typeof note.content === "string";

    title.textContent =
      this.#config.title ?? note.friendly_name ?? this.#config.entity;
    title.hidden = !title.textContent;

    let message = note.status === "ok" ? "" : (note.status_message ?? "");
    if (!state) message = `${this.#config.entity} doesn't exist.`;
    else if (!isLoaded) message = "This note isn't available right now.";
    status.textContent = message;
    status.hidden = !message;
    status.classList.toggle("error", !isLoaded || note.status === "error");

    // Without any text to show, the integration puts the message in `content`.
    const content = !isLoaded || note.content === message ? "" : note.content;
    body.hidden = !content;
    if (content !== this.#content) {
      this.#content = content;
      this.#renderContent();
    }
    this.#renderUpdated();
    this.#renderEdit();
  }

  #renderEdit() {
    if (!this.#parts || !this.#hass) return;
    const { edit, draft } = this.#parts;
    const { entity, editable } = this.#config;
    let stored = editable === false ? null : drafts.get(entity);
    if (stored && stored.text === plainBreaks(this.#content ?? "")) {
      // It did arrive in Drive, only the answer got lost.
      drafts.clear(entity);
      stored = null;
    }
    draft.hidden = !stored;
    edit.hidden =
      editable === false || !(stored || this.#state?.attributes.can_edit);
    edit.textContent = stored ? "Continue editing" : "Edit";
  }

  #edit() {
    // In HA's card editor the card is only an example.
    if (this.preview) return;
    NoteEditor.open(
      this.#hass,
      this.#config.entity,
      this.#config.title ||
        this.#state?.attributes.friendly_name ||
        this.#config.entity,
    );
  }

  async #renderContent() {
    const { body } = this.#parts;
    if (this.#plain) this.#plain.textContent = this.#content;
    if (!this.#markdown) {
      const ready = await loadMarkdown();
      // Another update may have finished this while the element was loading.
      if (!this.#markdown || !ready) {
        const element = document.createElement(ready ? MARKDOWN : "div");
        this.#plain = ready ? undefined : element;
        if (ready) {
          // Line breaks as in HA's own Markdown card.
          element.breaks = true;
          this.#markdown = element;
        } else {
          element.className = "plain";
          element.textContent = this.#content;
        }
        body.replaceChildren(element);
      }
    }
    if (this.#markdown) this.#markdown.content = this.#content;
  }

  #renderUpdated() {
    if (!this.#parts || !this.#hass) return;
    const { updated } = this.#parts;
    const date = new Date(this.#state?.state);
    updated.hidden =
      this.#config.show_updated === false || Number.isNaN(date.getTime());
    if (updated.hidden) return;
    updated.textContent = updatedText(date, this.#language);
    updated.title = date.toLocaleString(this.#language);
  }
}

if (!customElements.get(CARD)) {
  customElements.define(CARD, DriveNotesCard);
  window.customCards ??= [];
  window.customCards.push({
    type: CARD,
    name: "Drive Notes",
    description: "Shows a markdown note from Google Drive and lets you edit it.",
    preview: true,
    documentationURL: "https://github.com/minyfly/ha-drive-notes",
    getEntitySuggestion: (hass, entityId) =>
      isNote(hass, entityId)
        ? { config: { type: `custom:${CARD}`, entity: entityId } }
        : null,
  });
}
