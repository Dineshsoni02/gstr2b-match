"use strict";

// A chosen file is uploaded at once, and a large one takes a moment.
document.addEventListener("change", ({ target }) => {
  if (target.type === "file") target.form.requestSubmit();
});

document.addEventListener("submit", ({ target }) => {
  if (!target.dataset.busy) return;
  target.setAttribute("aria-busy", "true");
  target.querySelector("label span, button").textContent = target.dataset.busy;
});

// The note about a newer file would come back with every reload.
if (location.search.startsWith("?newer_file")) {
  history.replaceState(null, "", location.pathname);
}

document.addEventListener("click", async ({ target }) => {
  if (!target.dataset.copy) return;
  await navigator.clipboard.writeText(document.getElementById(target.dataset.copy).value);
  target.textContent = "Copied";
});

// Keys for many questions in a row: arrows or J and K move, Y and N answer, U takes it back.
const STEPS = { ArrowDown: 1, ArrowUp: -1, j: 1, k: -1 };

function moveFocus(line, step) {
  const lines = [...document.querySelectorAll(".line:has(button)")];
  const target = lines[line ? lines.indexOf(line) + step : 0];
  target?.querySelector("button").focus();
}

document.addEventListener("keydown", (event) => {
  if (event.ctrlKey || event.metaKey || event.altKey || event.repeat) return;
  if (event.target.matches("input, select, textarea")) return;
  const line = event.target.closest(".line");
  if (event.key in STEPS && (line || event.key === "j")) {
    event.preventDefault();
    moveFocus(line, STEPS[event.key]);
  } else {
    line?.querySelector(`[data-key="${CSS.escape(event.key.toLowerCase())}"]`)?.click();
  }
});

// The answer replaces the line and its buttons, so the focus goes to the next open question.
document.addEventListener("htmx:afterSettle", ({ target, detail }) => {
  const isAnswer = detail.requestConfig.verb === "post" && target.matches(".line");
  if (!isAnswer || document.activeElement !== document.body) return;
  let line = target;
  while (line?.matches(".answered, :not(:has(button))")) line = line.nextElementSibling;
  line?.querySelector("button")?.focus();
});

function report(message) {
  const trouble = document.getElementById("trouble");
  trouble.textContent = message;
  trouble.hidden = false;
}

document.addEventListener("htmx:sendError", () => {
  report("The program does not answer. Start it again and reload this page.");
});
document.addEventListener("htmx:responseError", () => {
  report("That did not work. Reload this page and try again.");
});
