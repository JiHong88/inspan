/* Render the same Mermaid sources that GitHub displays in the Markdown guides.
   Keep the source visible if the external renderer is unavailable. */
(() => {
  const sources = [...document.querySelectorAll("pre > code.language-mermaid")];
  if (!sources.length || !window.mermaid) return;
  const diagrams = sources.map((code) => {
    const element = document.createElement("div");
    element.className = "mermaid";
    const source = code.textContent;
    element.textContent = source;
    code.parentElement.replaceWith(element);
    return { element, source };
  });
  let rendering = false;
  let rerender = false;
  async function render() {
    if (rendering) {
      rerender = true;
      return;
    }
    rendering = true;
    const dark = document.documentElement.dataset.bsTheme === "dark";
    mermaid.initialize({
      startOnLoad: false,
      securityLevel: "strict",
      theme: dark ? "dark" : "neutral",
      fontFamily:
        "-apple-system, BlinkMacSystemFont, Segoe UI, Noto Sans KR, sans-serif",
    });
    for (const { element, source } of diagrams) {
      element.removeAttribute("data-processed");
      element.textContent = source;
      try {
        await mermaid.run({ nodes: [element] });
      } catch {
        element.replaceChildren();
        const message = document.createElement("p");
        message.className = "diagram-error";
        message.textContent =
          document.documentElement.lang === "ko"
            ? "그림을 표시하지 못했습니다. 아래 원문으로 흐름을 확인하세요."
            : "The diagram could not be displayed. Its source is shown below.";
        const pre = document.createElement("pre");
        pre.textContent = source;
        element.append(message, pre);
      }
    }
    rendering = false;
    if (rerender) {
      rerender = false;
      render();
    }
  }
  new MutationObserver(render).observe(document.documentElement, {
    attributes: true,
    attributeFilter: ["data-bs-theme"],
  });
  render();
})();
