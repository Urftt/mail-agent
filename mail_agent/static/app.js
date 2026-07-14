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

  const openTeacher = (button) => {
    if (!dialog) return;
    document.querySelector("#teach-message-id").value = button.dataset.messageId || "";
    document.querySelector("#teach-subject").textContent = button.dataset.subject || "(no subject)";
    document.querySelector("#teach-return-to").value = window.location.pathname + window.location.search;
    category.value = button.dataset.category || "unknown";
    destination.value = button.dataset.destination || destinations[category.value] || "Inbox";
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
    destination.value = destinations[category.value] || "Inbox";
  });

  document.querySelectorAll(".js-busy-form").forEach((form) => {
    form.addEventListener("submit", () => {
      const button = form.querySelector("button[type='submit']");
      if (!button) return;
      button.disabled = true;
      button.classList.add("is-busy");
      button.textContent = button.dataset.busyLabel || "Working…";
    });
  });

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
