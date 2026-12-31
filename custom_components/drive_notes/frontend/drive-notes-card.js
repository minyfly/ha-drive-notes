/**
 * Drive Notes card: shows one note. Loaded by the integration, no build step.
 *
 * Note text goes straight to HA's markdown element, never into a Markdown card's
 * `content` option: HA would run any templates in it.
 */

const CARD = "drive-notes-card";
const DOMAIN = "drive_notes";
const MARKDOWN = "ha-markdown";
const MARKDOWN_TIMEOUT = 10_000;
const CLOCK_INTERVAL = 30_000;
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
`;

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
      ],
      computeLabel: (schema) =>
        ({
          entity: "Note",
          title: "Title (the note's name if empty)",
          show_updated: "Show when the note was last changed",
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
    this.#renderUpdated();
  }

  disconnectedCallback() {
    clearInterval(this.#clock);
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
    const part = (name, tag = "div") => {
      const element = document.createElement(tag);
      element.className = name;
      card.append(element);
      return element;
    };
    this.#parts = {
      title: part("title", "h2"),
      status: part("status"),
      body: part("body"),
      updated: part("updated"),
    };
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
    description: "Shows a markdown note from Google Drive.",
    preview: true,
    documentationURL: "https://github.com/minyfly/ha-drive-notes",
    getEntitySuggestion: (hass, entityId) =>
      isNote(hass, entityId)
        ? { config: { type: `custom:${CARD}`, entity: entityId } }
        : null,
  });
}
