// MkDocs' built-in menu, without a dependency on optional highlight.js stylesheets.
(() => {
  const root = document.documentElement;
  const system = window.matchMedia("(prefers-color-scheme: dark)");
  const buttons = [...document.querySelectorAll("[data-bs-theme-value]")];
  let choice = root.dataset.bsTheme || "auto";
  try {
    choice = localStorage.getItem("mkdocs-colormode") || choice;
  } catch {
    /* Storage is optional. */
  }
  if (!["light", "dark", "auto"].includes(choice)) choice = "auto";
  function apply() {
    root.dataset.bsTheme =
      choice === "auto" ? (system.matches ? "dark" : "light") : choice;
    for (const button of buttons) {
      const selected = button.dataset.bsThemeValue === choice;
      button.setAttribute("aria-pressed", String(selected));
      button.querySelector(".fa-check")?.classList.toggle("d-none", !selected);
      if (selected) {
        const icon = document.querySelector("#theme-menu > i");
        if (icon) icon.className = button.querySelector("i").className;
      }
    }
  }
  for (const button of buttons) {
    button.addEventListener("click", () => {
      choice = button.dataset.bsThemeValue;
      try {
        localStorage.setItem("mkdocs-colormode", choice);
      } catch {
        /* Keep the in-memory choice. */
      }
      apply();
    });
  }
  system.addEventListener("change", () => {
    if (choice === "auto") apply();
  });
  apply();
})();
