"""Streamlit Custom Component v2 (CCv2) rich-text Word-style editor."""

from __future__ import annotations

import streamlit as st

_HTML = """
<div class="rte-wrap">
  <div class="rte-toolbar" role="toolbar" aria-label="Formatting toolbar">
    <button type="button" class="rte-btn" data-cmd="bold" title="Bold"><b>B</b></button>
    <button type="button" class="rte-btn" data-cmd="italic" title="Italic"><i>I</i></button>
    <button type="button" class="rte-btn" data-cmd="underline" title="Underline"><u>U</u></button>
    <span class="rte-sep"></span>
    <button type="button" class="rte-btn" data-block="H1" title="Heading 1">H1</button>
    <button type="button" class="rte-btn" data-block="H2" title="Heading 2">H2</button>
    <button type="button" class="rte-btn" data-block="H3" title="Heading 3">H3</button>
    <button type="button" class="rte-btn" data-block="P" title="Normal paragraph">P</button>
    <span class="rte-sep"></span>
    <button type="button" class="rte-btn" data-cmd="insertUnorderedList" title="Bullet list">&bull; List</button>
    <button type="button" class="rte-btn" data-cmd="insertOrderedList" title="Numbered list">1. List</button>
    <button type="button" class="rte-btn" data-action="insertTable" title="Insert 3x3 table">+ Table</button>
    <span class="rte-sep"></span>
    <button type="button" class="rte-btn" data-cmd="removeFormat" title="Clear formatting">Clear</button>
  </div>
  <div
    id="rte-editor"
    class="rte-editor"
    contenteditable="true"
    spellcheck="true"
    data-placeholder="Type here or paste formatted text from Microsoft Word / Google Docs (headings, bold, bullets, tables)..."
  ></div>
</div>
"""

_CSS = """
.rte-wrap {
  font-family: var(--st-font, system-ui, -apple-system, sans-serif);
  color: var(--st-text-color, #111827);
  background: var(--st-secondary-background-color, #f8fafc);
  border: 1px solid var(--st-widget-border-color, var(--st-border-color, #cbd5e1));
  border-radius: var(--st-base-radius, 0.5rem);
  overflow: hidden;
}
.rte-toolbar {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 4px;
  padding: 6px 8px;
  background: var(--st-secondary-background-color, #f1f5f9);
  border-bottom: 1px solid var(--st-border-color, #cbd5e1);
}
.rte-btn {
  appearance: none;
  background: var(--st-background-color, #ffffff);
  color: var(--st-text-color, #111827);
  border: 1px solid var(--st-border-color, #cbd5e1);
  border-radius: var(--st-button-radius, 0.35rem);
  padding: 4px 9px;
  font-size: 13px;
  line-height: 1.25;
  cursor: pointer;
}
.rte-btn:hover {
  border-color: var(--st-primary-color, #ff4b4b);
}
.rte-sep {
  width: 1px;
  height: 18px;
  background: var(--st-border-color, #cbd5e1);
  margin: 0 3px;
}
.rte-editor {
  min-height: 240px;
  max-height: 520px;
  overflow-y: auto;
  padding: 12px 14px;
  background: var(--st-background-color, #ffffff);
  color: var(--st-text-color, #111827);
  font-size: 15px;
  line-height: 1.55;
  outline: none;
}
.rte-editor:empty::before {
  content: attr(data-placeholder);
  opacity: 0.55;
  pointer-events: none;
}
.rte-editor h1, .rte-editor h2, .rte-editor h3 {
  color: var(--st-heading-color, var(--st-text-color, inherit));
  margin: 0.55em 0 0.3em;
}
.rte-editor p {
  margin: 0.35em 0;
}
.rte-editor ul, .rte-editor ol {
  margin: 0.4em 0 0.4em 1.4em;
  padding-left: 0.6em;
}
.rte-editor table {
  border-collapse: collapse;
  width: 100%;
  margin: 0.6em 0;
}
.rte-editor th, .rte-editor td {
  border: 1px solid var(--st-border-color, #94a3b8);
  padding: 6px 10px;
  min-width: 60px;
  text-align: left;
}
.rte-editor th {
  background: var(--st-secondary-background-color, #f1f5f9);
  font-weight: 600;
}
"""

_JS = """
export default function (component) {
  const { data, parentElement, setStateValue } = component;
  const editor = parentElement.querySelector("#rte-editor");
  const toolbar = parentElement.querySelector(".rte-toolbar");
  if (!editor || !toolbar) return;

  if (data && typeof data.placeholder === "string") {
    editor.setAttribute("data-placeholder", data.placeholder);
  }

  const nextHtml = (data && typeof data.html === "string") ? data.html : "";
  const isFocused = parentElement.activeElement === editor || document.activeElement === editor;
  if (!isFocused && editor.innerHTML !== nextHtml) {
    editor.innerHTML = nextHtml;
  }

  let debounceTimer = null;
  const emitNow = () => {
    if (debounceTimer) {
      clearTimeout(debounceTimer);
      debounceTimer = null;
    }
    setStateValue("html", editor.innerHTML);
  };
  const emitSoon = () => {
    if (debounceTimer) clearTimeout(debounceTimer);
    debounceTimer = setTimeout(() => {
      setStateValue("html", editor.innerHTML);
      debounceTimer = null;
    }, 250);
  };

  editor.oninput = () => emitSoon();
  editor.onblur = () => emitNow();
  editor.onpaste = () => {
    setTimeout(emitNow, 50);
  };

  const buttons = toolbar.querySelectorAll("button.rte-btn");
  buttons.forEach((btn) => {
    btn.onmousedown = (e) => {
      e.preventDefault();
    };
    btn.onclick = () => {
      editor.focus();
      const cmd = btn.getAttribute("data-cmd");
      const block = btn.getAttribute("data-block");
      const action = btn.getAttribute("data-action");
      if (cmd) {
        document.execCommand(cmd, false, null);
      } else if (block) {
        document.execCommand("formatBlock", false, block);
      } else if (action === "insertTable") {
        const tableHtml =
          "<table><thead><tr><th>Column 1</th><th>Column 2</th><th>Column 3</th></tr></thead>" +
          "<tbody><tr><td>Item 1</td><td>Value 1</td><td>Notes</td></tr>" +
          "<tr><td>Item 2</td><td>Value 2</td><td>Notes</td></tr></tbody></table><p><br></p>";
        document.execCommand("insertHTML", false, tableHtml);
      }
      emitNow();
    };
  });

  return () => {
    if (debounceTimer) clearTimeout(debounceTimer);
  };
}
"""

_RICH_EDITOR = st.components.v2.component(
    "rich_text_editor",
    html=_HTML,
    css=_CSS,
    js=_JS,
)


def rich_text_editor(
    *,
    key: str = "rich_input_editor",
    initial_html: str = "",
    placeholder: str = (
        "Type here or paste formatted text from Microsoft Word / Google Docs "
        "(headings, bold, bullets, tables)..."
    ),
) -> str:
    """Render a Word-style rich text editor and return the current HTML string."""
    component_state = st.session_state.get(key, {})
    current_html = component_state.get("html", initial_html) if isinstance(component_state, dict) else initial_html
    result = _RICH_EDITOR(
        key=key,
        data={"html": current_html, "placeholder": placeholder},
        default={"html": current_html},
        on_html_change=lambda: None,
    )
    if hasattr(result, "html") and isinstance(result.html, str):
        return result.html
    return current_html
