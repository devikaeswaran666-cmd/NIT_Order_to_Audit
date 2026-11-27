(() => {
  const workspace = document.getElementById("orderIntelligence");
  if (!workspace) {
    return;
  }

  const csrfToken = document.querySelector('meta[name="csrf-token"]')?.content;
  const impactForm = document.getElementById("orderImpactForm");
  const impactResult = document.getElementById("orderImpactResult");
  const impactUrl = document.getElementById("orderImpactUrl")?.value;

  function appendText(parent, tag, className, text) {
    const element = document.createElement(tag);
    if (className) {
      element.className = className;
    }
    element.textContent = text;
    parent.append(element);
    return element;
  }

  function formatMoney(paise) {
    return new Intl.NumberFormat("en-IN", {
      style: "currency",
      currency: "INR",
      minimumFractionDigits: 2,
    }).format(paise / 100);
  }

  function showResultError(container, message) {
    container.hidden = false;
    container.replaceChildren();
    container.classList.add("is-error");
    appendText(container, "strong", "impact-result-title", "Unable to calculate");
    appendText(container, "p", "impact-result-copy", message);
  }

  function renderImpact(result) {
    impactResult.hidden = false;
    impactResult.classList.remove("is-error");
    impactResult.replaceChildren();

    const heading = document.createElement("div");
    heading.className = "impact-result-heading";
    appendText(
      heading,
      "strong",
      "impact-result-title",
      `${result.product} · ${result.quantity_packets.toLocaleString("en-IN")} packets`,
    );
    const promiseLabel = result.promise.can_fulfill
      ? `${result.promise.status} · ${result.promise.fulfillment_date}`
      : `${result.promise.status} · short ${result.promise.shortfall_packets.toLocaleString("en-IN")} packets by ${result.promise.requested_by}`;
    appendText(
      heading,
      "span",
      result.promise.can_fulfill ? "promise-pill is-ready" : "promise-pill is-warning",
      promiseLabel,
    );
    impactResult.append(heading);

    const summary = document.createElement("div");
    summary.className = "impact-summary-grid";
    const summaryItems = [
      [
        "Current finished stock",
        `${result.finished_goods.current_packets.toLocaleString("en-IN")} packets`,
      ],
      [
        "Free after open orders",
        `${result.promise.available_now_packets.toLocaleString("en-IN")} packets`,
      ],
      [
        "Production to plan",
        `${result.production_packets_to_plan.toLocaleString("en-IN")} packets`,
      ],
      [
        "Projected after this order",
        `${result.finished_goods.after_existing_orders_and_new_order_packets.toLocaleString("en-IN")} packets`,
      ],
      ["Estimated invoice", result.estimated_invoice.total],
      [
        "Customer outstanding after invoice",
        result.customer_outstanding.after_estimated_invoice,
      ],
    ];
    summaryItems.forEach(([label, value]) => {
      const item = document.createElement("div");
      item.className = "impact-summary-item";
      appendText(item, "small", "", label);
      appendText(item, "strong", "", value);
      summary.append(item);
    });
    impactResult.append(summary);

    const gstLine =
      result.estimated_invoice.type === "IGST"
        ? `Estimated IGST: ${formatMoney(result.estimated_invoice.igst_paise)}`
        : `Estimated CGST: ${formatMoney(result.estimated_invoice.cgst_paise)} · SGST: ${formatMoney(result.estimated_invoice.sgst_paise)}`;
    appendText(
      impactResult,
      "p",
      "impact-tax-note",
      `Taxable ${result.estimated_invoice.taxable} · ${gstLine} · GST state is configured as ${workspace.dataset.gstState}.`,
    );
    if (result.dispatch_data_ambiguous) {
      appendText(
        impactResult,
        "p",
        "impact-method-note",
        "At least one open multi-product order has only order-level dispatch records. Its full quantity is conservatively treated as open because dispatches cannot be assigned to individual products.",
      );
    }

    const materialsHeading = document.createElement("strong");
    materialsHeading.className = "impact-section-title";
    materialsHeading.textContent = "Materials for the production shortfall";
    impactResult.append(materialsHeading);

    if (!result.bom_available) {
      appendText(
        impactResult,
        "p",
        "impact-method-note",
        "No active BOM is recorded for this product. Material demand cannot be estimated until a real BOM is configured.",
      );
    } else if (result.materials.length === 0) {
      appendText(
        impactResult,
        "p",
        "impact-method-note",
        "The BOM has no active raw materials to calculate.",
      );
    } else {
      const list = document.createElement("div");
      list.className = "impact-material-list";
      result.materials.forEach((material) => {
        const row = document.createElement("div");
        row.className = "impact-material-row";
        const copy = document.createElement("span");
        copy.className = "impact-material-copy";
        appendText(copy, "strong", "", material.name);
        appendText(
          copy,
          "small",
          "",
          `${material.required} estimated · ${material.balance} in ledger · ${material.remaining} projected`,
        );
        appendText(
          row,
          "span",
          material.sufficient ? "material-status is-ready" : "material-status is-warning",
          material.sufficient ? "Available" : "Short",
        );
        row.prepend(copy);
        list.append(row);
      });
      impactResult.append(list);
      const estimatedCost = result.materials.reduce(
        (total, material) => total + material.estimated_cost_paise,
        0,
      );
      appendText(
        impactResult,
        "p",
        "impact-method-note",
        `Estimated material cost for the additional planned output: ${formatMoney(estimatedCost)}. Forecast only; stock is not reserved.`,
      );
    }

    appendText(
      impactResult,
      "p",
      "impact-method-note",
      "Simulation only. A promise check does not allocate stock, approve an order, create an invoice, or reserve production.",
    );
  }

  if (impactForm && impactResult && impactUrl) {
    impactForm.addEventListener("submit", async (event) => {
      event.preventDefault();
      const submit = impactForm.querySelector('button[type="submit"]');
      submit.disabled = true;
      submit.setAttribute("aria-busy", "true");
      impactResult.hidden = false;
      impactResult.classList.remove("is-error");
      impactResult.textContent = "Checking stock, open orders, production plans, and the customer balance…";
      try {
        const response = await fetch(impactUrl, {
          method: "POST",
          headers: {
            "Content-Type": "application/json",
            "X-CSRFToken": csrfToken || "",
          },
          body: JSON.stringify(Object.fromEntries(new FormData(impactForm))),
        });
        const payload = await response.json();
        if (!response.ok) {
          throw new Error(payload.error || "The order impact request could not be completed.");
        }
        renderImpact(payload);
      } catch (error) {
        showResultError(
          impactResult,
          error instanceof Error ? error.message : "The calculation failed. Try again.",
        );
      } finally {
        submit.disabled = false;
        submit.removeAttribute("aria-busy");
      }
    });
  }

  const vault = document.getElementById("offlineOrderVault");
  const vaultForm = document.getElementById("offlineOrderForm");
  const vaultList = document.getElementById("vaultOrderList");
  const vaultFeedback = document.getElementById("vaultFeedback");
  const vaultConnection = document.getElementById("vaultConnection");
  const syncButton = document.getElementById("syncVaultOrders");
  const syncUrl = document.getElementById("offlineOrderSyncUrl")?.value;

  if (!vault || !vaultForm || !vaultList || !vaultFeedback || !syncButton) {
    return;
  }

  const storageKey = `orderAudit.offlineOrders.v1.user.${workspace.dataset.vaultUserId}`;
  let savedOrders = [];
  let storageAvailable = true;
  let syncInProgress = false;

  function readOrders() {
    try {
      const stored = JSON.parse(localStorage.getItem(storageKey) || "[]");
      if (!Array.isArray(stored)) {
        throw new Error("The saved-order data is not a list.");
      }
      savedOrders = stored.filter(
        (order) =>
          order &&
          typeof order.client_order_id === "string" &&
          (order.sync_status === "pending" || order.sync_status === "synced"),
      );
    } catch (error) {
      storageAvailable = false;
      vaultFeedback.textContent =
        error instanceof Error
          ? `This browser could not read its saved-order vault: ${error.message}`
          : "This browser could not read its saved-order vault.";
    }
  }

  function persistOrders() {
    try {
      localStorage.setItem(storageKey, JSON.stringify(savedOrders));
      storageAvailable = true;
      return true;
    } catch (error) {
      storageAvailable = false;
      vaultFeedback.textContent =
        error instanceof Error
          ? `This browser could not save the order locally: ${error.message}`
          : "This browser could not save the order locally.";
      return false;
    }
  }

  function labelFor(selectId, value) {
    const option = document.querySelector(`#${selectId} option[value="${CSS.escape(String(value))}"]`);
    return option ? option.textContent.trim() : `Record #${value}`;
  }

  function renderVault() {
    vaultList.replaceChildren();
    if (savedOrders.length === 0) {
      appendText(
        vaultList,
        "p",
        "vault-empty",
        "Your device has no saved orders yet.",
      );
      return;
    }

    [...savedOrders].reverse().forEach((order) => {
      const item = document.createElement("article");
      item.className = "vault-order-card";
      const copy = document.createElement("span");
      copy.className = "vault-order-copy";
      appendText(
        copy,
        "strong",
        "",
        `${labelFor("vaultCustomer", order.customer_id)} · ${labelFor("vaultProduct", order.product_id)}`,
      );
      appendText(
        copy,
        "small",
        "",
        `${Number(order.quantity_packets).toLocaleString("en-IN")} packets · requested ${order.requested_by}`,
      );
      item.append(copy);
      appendText(
        item,
        "span",
        order.sync_status === "synced" ? "vault-status is-synced" : "vault-status is-pending",
        order.sync_status === "synced"
          ? `Synced · ${order.order_number}`
          : "Saved on this device",
      );
      vaultList.append(item);
    });
  }

  function updateConnection() {
    const online = navigator.onLine;
    vaultConnection.classList.toggle("is-online", online);
    const icon = document.createElement("i");
    icon.className = "bi bi-circle-fill";
    icon.setAttribute("aria-hidden", "true");
    vaultConnection.replaceChildren(
      icon,
      document.createTextNode(online ? " Online" : " Offline"),
    );
  }

  function makeClientOrderId() {
    if (crypto.randomUUID) {
      return crypto.randomUUID();
    }
    const bytes = new Uint8Array(16);
    crypto.getRandomValues(bytes);
    bytes[6] = (bytes[6] & 0x0f) | 0x40;
    bytes[8] = (bytes[8] & 0x3f) | 0x80;
    const hex = Array.from(bytes, (byte) => byte.toString(16).padStart(2, "0")).join("");
    return `${hex.slice(0, 8)}-${hex.slice(8, 12)}-${hex.slice(12, 16)}-${hex.slice(16, 20)}-${hex.slice(20)}`;
  }

  async function syncQueuedOrders() {
    if (!navigator.onLine || syncInProgress || !syncUrl || !storageAvailable) {
      if (!navigator.onLine) {
        vaultFeedback.textContent =
          "Offline: new orders stay saved on this device and will sync when connectivity returns.";
      }
      return;
    }

    const pending = savedOrders.filter((order) => order.sync_status === "pending");
    if (pending.length === 0) {
      if (savedOrders.length > 0) {
        vaultFeedback.textContent = "All saved orders are already synced. Repeated syncs will not create duplicates.";
      }
      return;
    }

    syncInProgress = true;
    syncButton.disabled = true;
    vaultFeedback.textContent = `Synchronizing ${pending.length} saved order(s)…`;
    try {
      for (const order of pending) {
        const response = await fetch(syncUrl, {
          method: "POST",
          headers: {
            "Content-Type": "application/json",
            "X-CSRFToken": csrfToken || "",
          },
          body: JSON.stringify(order),
        });
        const payload = await response.json();
        if (!response.ok) {
          throw new Error(payload.error || "The saved order could not be synchronized.");
        }
        order.sync_status = "synced";
        order.order_number = payload.order_number;
        order.duplicate_sync = payload.duplicate;
        if (!persistOrders()) {
          throw new Error("The server accepted the order, but this browser could not record the sync result. A retry is safe because the server deduplicates this order.");
        }
        renderVault();
        vaultFeedback.textContent = payload.duplicate
          ? `${payload.order_number} was already received. No duplicate order was created.`
          : `${payload.order_number} synced to the verification queue.`;
      }
    } catch (error) {
      vaultFeedback.textContent =
        error instanceof Error
          ? `${error.message} The order remains in the device vault for a safe retry.`
          : "Synchronization failed. The order remains in the device vault for a safe retry.";
    } finally {
      syncInProgress = false;
      syncButton.disabled = false;
      renderVault();
    }
  }

  vaultForm.addEventListener("submit", (event) => {
    event.preventDefault();
    if (!storageAvailable) {
      vaultFeedback.textContent =
        "The order was not saved: enable browser storage or clear space before trying again.";
      return;
    }

    const formData = new FormData(vaultForm);
    const quantity = Number(formData.get("quantity_packets"));
    if (!Number.isSafeInteger(quantity) || quantity < 1 || quantity > 1_000_000) {
      vaultFeedback.textContent = "Enter a whole-packet quantity between 1 and 1,000,000.";
      return;
    }

    const order = {
      client_order_id: makeClientOrderId(),
      customer_id: String(formData.get("customer_id")),
      product_id: String(formData.get("product_id")),
      quantity_packets: quantity,
      requested_by: String(formData.get("requested_by")),
      sync_status: "pending",
      saved_at: new Date().toISOString(),
    };
    savedOrders.push(order);
    if (!persistOrders()) {
      savedOrders.pop();
      renderVault();
      return;
    }

    vaultForm.reset();
    const dateInput = vaultForm.querySelector('input[name="requested_by"]');
    dateInput.value = dateInput.min;
    renderVault();
    vaultFeedback.textContent = navigator.onLine
      ? "Order saved to this device. Synchronizing it with the server…"
      : "Order saved to this device while offline. It will sync when connectivity returns.";
    syncQueuedOrders();
  });

  syncButton.addEventListener("click", syncQueuedOrders);
  window.addEventListener("online", () => {
    updateConnection();
    syncQueuedOrders();
  });
  window.addEventListener("offline", () => {
    updateConnection();
    vaultFeedback.textContent =
      "Offline: new orders stay saved on this device and will sync when connectivity returns.";
  });

  readOrders();
  renderVault();
  updateConnection();
  if (navigator.onLine) {
    syncQueuedOrders();
  }
})();
