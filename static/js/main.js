document.addEventListener("DOMContentLoaded", () => {
  const copyButtons = document.querySelectorAll("[data-copy-target]");
  copyButtons.forEach((button) => {
    button.addEventListener("click", async () => {
      const targetId = button.getAttribute("data-copy-target");
      const input = document.getElementById(targetId);
      if (!input) return;
      try {
        await navigator.clipboard.writeText(input.value);
        const originalText = button.textContent;
        button.textContent = "Copied";
        setTimeout(() => {
          button.textContent = originalText;
        }, 1800);
      } catch (_err) {
        input.select();
      }
    });
  });

  const aiForms = document.querySelectorAll("[data-ai-loading-form]");
  aiForms.forEach((form) => {
    form.addEventListener("submit", (event) => {
      const submitter = event.submitter || form.querySelector('button[type="submit"]');
      if (submitter && submitter.dataset.loadingLabel) {
        submitter.textContent = submitter.dataset.loadingLabel;
        submitter.disabled = true;
      }
    });
  });

  const confirmControls = document.querySelectorAll("[data-confirm]");
  confirmControls.forEach((el) => {
    if (el.tagName === "FORM") {
      el.addEventListener("submit", (event) => {
        const msg = el.getAttribute("data-confirm");
        if (msg && !window.confirm(msg)) {
          event.preventDefault();
        }
      });
    } else {
      el.addEventListener("click", (event) => {
        const msg = el.getAttribute("data-confirm");
        if (msg && !window.confirm(msg)) {
          event.preventDefault();
        }
      });
    }
  });
});
