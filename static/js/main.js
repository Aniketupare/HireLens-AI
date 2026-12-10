document.addEventListener("DOMContentLoaded", () => {
  // 1. Copyable links
  document.querySelectorAll("[data-copy-target]").forEach((button) => {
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

  // 2. Async loading feedback on external API forms
  document.querySelectorAll("[data-ai-loading-form]").forEach((form) => {
    form.addEventListener("submit", (event) => {
      const submitter = event.submitter || form.querySelector('button[type="submit"]');
      if (submitter && submitter.dataset.loadingLabel) {
        submitter.textContent = submitter.dataset.loadingLabel;
        submitter.disabled = true;
      }
    });
  });

  // 3. Confirmation prompt for destructive actions
  document.querySelectorAll("[data-confirm]").forEach((el) => {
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

  // 4. Independent Show / Hide Password eye toggle on every password field
  document.querySelectorAll('input[type="password"]').forEach((input) => {
    if (input.dataset.passwordEnhanced === "1" || input.closest(".hl-password-wrap")) return;
    input.dataset.passwordEnhanced = "1";

    const wrapper = document.createElement("div");
    wrapper.className = "hl-password-wrap";
    input.parentNode.insertBefore(wrapper, input);
    wrapper.appendChild(input);

    const toggleBtn = document.createElement("button");
    toggleBtn.type = "button";
    toggleBtn.className = "hl-password-toggle";
    toggleBtn.setAttribute("data-password-toggle", "");
    toggleBtn.setAttribute("aria-pressed", "false");
    toggleBtn.setAttribute("aria-label", "Show password");

    const icon = document.createElement("i");
    icon.className = "bi bi-eye";
    icon.setAttribute("aria-hidden", "true");
    toggleBtn.appendChild(icon);

    toggleBtn.addEventListener("click", () => {
      const revealing = input.type === "password";
      input.type = revealing ? "text" : "password";
      toggleBtn.setAttribute("aria-pressed", revealing ? "true" : "false");
      toggleBtn.setAttribute("aria-label", revealing ? "Hide password" : "Show password");
      icon.className = revealing ? "bi bi-eye-slash" : "bi bi-eye";
    });

    wrapper.appendChild(toggleBtn);
  });

  // 5. Collapsible Sidebar Category Toggles
  document.querySelectorAll("[data-nav-toggle]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const targetId = btn.getAttribute("aria-controls");
      const list = targetId ? document.getElementById(targetId) : null;
      if (!list) return;
      const expanded = btn.getAttribute("aria-expanded") === "true";
      btn.setAttribute("aria-expanded", expanded ? "false" : "true");
      list.hidden = expanded;
    });
  });

  // 6. Accessible Tab Widgets with find-in-page beforematch & keyboard arrows
  document.querySelectorAll("[data-tabs]").forEach((container) => {
    const tablist = container.querySelector('[role="tablist"]');
    const tabs = Array.from(container.querySelectorAll('[role="tab"]'));
    const panels = Array.from(container.querySelectorAll('[role="tabpanel"]'));
    if (!tablist || !tabs.length || !panels.length) return;

    function activateTab(selectedTab, { moveFocus = false, updateHash = true } = {}) {
      const targetKey = selectedTab.dataset.tabTarget || selectedTab.dataset.tabKey;
      tabs.forEach((tab) => {
        const isSel = tab === selectedTab;
        tab.setAttribute("aria-selected", isSel ? "true" : "false");
        tab.tabIndex = isSel ? 0 : -1;
        tab.toggleAttribute("focusgroupstart", isSel);
      });
      panels.forEach((panel) => {
        const match = panel.dataset.tabPanel === targetKey;
        if (match) {
          panel.removeAttribute("hidden");
          panel.tabIndex = 0;
        } else {
          panel.setAttribute("hidden", "until-found");
          panel.removeAttribute("tabindex");
        }
      });
      if (moveFocus) {
        selectedTab.focus();
      }
      selectedTab.scrollIntoView({ block: "nearest", inline: "nearest" });
      if (updateHash && targetKey) {
        try {
          history.replaceState(null, "", `#tab-${targetKey}`);
        } catch (_e) {}
      }
    }

    tabs.forEach((tab, idx) => {
      tab.addEventListener("click", () => activateTab(tab));
      tab.addEventListener("keydown", (event) => {
        let nextIdx = null;
        if (event.key === "ArrowRight") nextIdx = (idx + 1) % tabs.length;
        else if (event.key === "ArrowLeft") nextIdx = (idx - 1 + tabs.length) % tabs.length;
        else if (event.key === "Home") nextIdx = 0;
        else if (event.key === "End") nextIdx = tabs.length - 1;
        if (nextIdx !== null) {
          event.preventDefault();
          activateTab(tabs[nextIdx], { moveFocus: true });
        }
      });
    });

    panels.forEach((panel) => {
      panel.addEventListener("beforematch", () => {
        const matchingTab = tabs.find((t) => (t.dataset.tabTarget || t.dataset.tabKey) === panel.dataset.tabPanel);
        if (matchingTab) activateTab(matchingTab, { updateHash: false });
      });
    });

    // Honor URL hash (#tab-history) or server-hinted default tab (e.g. active timeline filters)
    const hashKey = (window.location.hash || "").replace(/^#tab-/, "");
    const serverDefault = container.dataset.defaultTab || "";
    const initialTab =
      tabs.find((t) => (t.dataset.tabTarget || t.dataset.tabKey) === hashKey) ||
      tabs.find((t) => (t.dataset.tabTarget || t.dataset.tabKey) === serverDefault) ||
      tabs.find((t) => t.getAttribute("aria-selected") === "true") ||
      tabs[0];
    if (initialTab) {
      activateTab(initialTab, { updateHash: false });
    }
  });
});
