(() => {
  "use strict";

  const destinations = {
    important: "Inbox",
    personal: "Inbox",
    transactional: "Transactions",
    support: "Support",
    newsletter: "Newsletters",
    marketing: "Marketing",
    spam: "Spam Review",
    suspicious: "Security Review",
    unknown: "Inbox",
  };

  const dialog = document.querySelector("#teach-dialog");
  const teachButtons = Array.from(document.querySelectorAll(".js-teach"));
  const category = document.querySelector("#teach-category");
  const destination = document.querySelector("#teach-destination");
  let activeCardIndex = -1;

  const syncDestinationField = (select, focusCustom = false) => {
    if (!select) return;
    const field = select.closest(".destination-field");
    const custom = field?.querySelector("[data-custom-destination]");
    if (!custom) return;
    const usesCustom = select.value === "__custom__";
    custom.hidden = !usesCustom;
    custom.disabled = !usesCustom;
    custom.required = usesCustom;
    if (usesCustom && focusCustom) custom.focus();
  };

  const setDestination = (select, value) => {
    if (!select) return;
    const desired = value || "Inbox";
    const known = Array.from(select.options).some(
      (option) => option.value === desired && option.value !== "__custom__",
    );
    const custom = select
      .closest(".destination-field")
      ?.querySelector("[data-custom-destination]");
    if (known) {
      select.value = desired;
      if (custom) custom.value = "";
    } else {
      select.value = "__custom__";
      if (custom) custom.value = desired;
    }
    syncDestinationField(select);
  };

  document.querySelectorAll("[data-destination-select]").forEach((select) => {
    syncDestinationField(select);
    select.addEventListener("change", () => syncDestinationField(select, true));
  });

  const openTeacher = (button) => {
    if (!dialog) return;
    document.querySelector("#teach-message-id").value = button.dataset.messageId || "";
    document.querySelector("#teach-subject").textContent = button.dataset.subject || "(no subject)";
    document.querySelector("#teach-return-to").value = window.location.pathname + window.location.search;
    category.value = button.dataset.category || "unknown";
    setDestination(
      destination,
      button.dataset.destination || destinations[category.value] || "Inbox",
    );
    dialog.showModal();
    category.focus();
  };

  teachButtons.forEach((button) => {
    button.addEventListener("click", () => openTeacher(button));
  });

  document.querySelectorAll(".js-dialog-close").forEach((button) => {
    button.addEventListener("click", () => dialog?.close());
  });

  dialog?.addEventListener("click", (event) => {
    if (event.target === dialog) dialog.close();
  });

  category?.addEventListener("change", () => {
    setDestination(destination, destinations[category.value] || "Inbox");
  });

  const scanStatus = document.querySelector("[data-scan-status]");
  const scanCopy = scanStatus?.querySelector("[data-scan-copy]");
  const scanButton = document.querySelector(".scan-form button[type='submit']");

  const renderScanStatus = (status) => {
    if (!scanStatus || !scanCopy) return;
    const state = status.state || "idle";
    const processed = Number(status.processed || 0);
    const total = Number(status.total || 0);
    scanStatus.dataset.state = state;
    scanStatus.className = `scan-status scan-status--${state}`;

    if (state === "running") {
      scanCopy.textContent = total
        ? `Gemma reviewed ${processed} of ${total}. Keep reviewing while it works.`
        : "Checking for unseen mail. Keep reviewing while it works.";
      if (scanButton) {
        scanButton.disabled = true;
        scanButton.textContent = "Gemma is working…";
      }
    } else if (state === "completed") {
      const count = Number(status.count || 0);
      scanCopy.textContent = `Scan complete. Added ${count} message${count === 1 ? "" : "s"}. Refreshing the queue…`;
    } else if (state === "error") {
      scanCopy.textContent = status.error || "The scan failed.";
      if (scanButton) {
        scanButton.disabled = false;
        scanButton.textContent = "Try again";
      }
    }
  };

  const pollScan = async () => {
    if (!scanStatus || scanStatus.dataset.state !== "running") return;
    try {
      const response = await fetch("/api/scan-status", {
        cache: "no-store",
        headers: { Accept: "application/json" },
      });
      if (!response.ok) throw new Error(`status ${response.status}`);
      const status = await response.json();
      renderScanStatus(status);
      if (status.state === "completed") {
        window.setTimeout(() => window.location.reload(), 500);
        return;
      }
    } catch (_error) {
      if (scanCopy) scanCopy.textContent = "Scan is still running; reconnecting to progress…";
    }
    if (scanStatus.dataset.state === "running") window.setTimeout(pollScan, 1000);
  };

  if (scanStatus?.dataset.state === "running") pollScan();

  const cards = Array.from(document.querySelectorAll("[data-review-card]"));
  const focusCard = (nextIndex) => {
    if (!cards.length) return;
    activeCardIndex = Math.max(0, Math.min(cards.length - 1, nextIndex));
    cards.forEach((card, index) => card.classList.toggle("is-keyboard-active", index === activeCardIndex));
    cards[activeCardIndex].scrollIntoView({ behavior: "smooth", block: "center" });
  };

  document.addEventListener("keydown", (event) => {
    if (dialog?.open) return;
    const target = event.target;
    if (target instanceof HTMLInputElement || target instanceof HTMLTextAreaElement || target instanceof HTMLSelectElement) return;
    if (event.key.toLowerCase() === "j") {
      event.preventDefault();
      focusCard(activeCardIndex + 1);
    } else if (event.key.toLowerCase() === "k") {
      event.preventDefault();
      focusCard(activeCardIndex < 0 ? 0 : activeCardIndex - 1);
    } else if (event.key.toLowerCase() === "e" && activeCardIndex >= 0) {
      event.preventDefault();
      const teach = cards[activeCardIndex].querySelector(".js-teach");
      if (teach) openTeacher(teach);
    }
  });
})();
