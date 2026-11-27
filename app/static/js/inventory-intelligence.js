(() => {
  const root = document.getElementById("inventoryIntelligence");
  if (!root) {
    return;
  }

  const csrfToken = document.querySelector('meta[name="csrf-token"]')?.content || "";
  const catalog = JSON.parse(
    document.getElementById("inventoryCatalog")?.textContent || "{}",
  );
  const recallTraces = JSON.parse(
    document.getElementById("inventoryRecallData")?.textContent || "[]",
  );

  function byId(id) {
    return document.getElementById(id);
  }

  function showFeedback(element, message, isError = false) {
    if (!element) {
      return;
    }
    element.hidden = false;
    element.textContent = message;
    element.classList.toggle("is-error", isError);
  }

  async function postJson(url, payload = {}) {
    const response = await fetch(url, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        "X-CSRFToken": csrfToken,
      },
      body: JSON.stringify(payload),
    });
    const result = await response.json();
    if (!response.ok) {
      throw new Error(result.error || "The inventory action could not be completed.");
    }
    return result;
  }

  function formPayload(form) {
    return Object.fromEntries(new FormData(form));
  }

  function setBusy(form, busy) {
    const button = form.querySelector('button[type="submit"]');
    if (button) {
      button.disabled = busy;
    }
  }

  const countForm = byId("stockCountForm");
  const stockType = byId("countStockType");
  const countItem = byId("countItem");
  if (stockType && countItem) {
    const refreshItems = () => {
      const source = stockType.value === "raw_material" ? catalog.materials : catalog.products;
      const priorValue = countItem.value;
      countItem.replaceChildren();
      source.forEach((item) => {
        const option = document.createElement("option");
        option.value = item.id;
        option.textContent = stockType.value === "raw_material"
          ? `${item.name} · ${item.unit}`
          : item.name;
        countItem.append(option);
      });
      if (source.some((item) => String(item.id) === priorValue)) {
        countItem.value = priorValue;
      }
      const quantity = byId("countQuantity");
      if (quantity) {
        quantity.step = stockType.value === "raw_material" ? "0.001" : "1";
      }
    };
    stockType.addEventListener("change", refreshItems);
    refreshItems();
  }

  if (countForm) {
    const feedback = byId("stockCountFeedback");
    const url = byId("inventoryCountApiUrl")?.value;
    countForm.addEventListener("submit", async (event) => {
      event.preventDefault();
      setBusy(countForm, true);
      try {
        const result = await postJson(url, formPayload(countForm));
        showFeedback(
          feedback,
          `Physical count #${result.id} saved as pending review. Ledger stock has not changed.`,
        );
        window.setTimeout(() => window.location.reload(), 1300);
      } catch (error) {
        showFeedback(feedback, error.message, true);
        setBusy(countForm, false);
      }
    });
  }

  const receiptForm = byId("lotReceiptForm");
  if (receiptForm) {
    const feedback = byId("lotReceiptFeedback");
    const url = byId("inventoryLotApiUrl")?.value;
    receiptForm.addEventListener("submit", async (event) => {
      event.preventDefault();
      setBusy(receiptForm, true);
      try {
        const result = await postJson(url, formPayload(receiptForm));
        showFeedback(feedback, `Lot receipt #${result.id} saved with its stock-ledger movement.`);
        window.setTimeout(() => window.location.reload(), 1300);
      } catch (error) {
        showFeedback(feedback, error.message, true);
        setBusy(receiptForm, false);
      }
    });
  }

  document.querySelectorAll(".inventory-review-button").forEach((button) => {
    button.addEventListener("click", async () => {
      if (!window.confirm("Review this count and post an adjustment if it differs from ledger stock?")) {
        return;
      }
      button.disabled = true;
      try {
        const result = await postJson(button.dataset.reviewUrl);
        showFeedback(
          byId("stockCountFeedback"),
          result.status === "adjusted"
            ? "Count approved; a stock-ledger adjustment was posted."
            : "Count confirmed; no stock adjustment was required.",
        );
        window.setTimeout(() => window.location.reload(), 1100);
      } catch (error) {
        showFeedback(byId("stockCountFeedback"), error.message, true);
        button.disabled = false;
      }
    });
  });

  function appendText(parent, tag, className, value) {
    const element = document.createElement(tag);
    if (className) {
      element.className = className;
    }
    element.textContent = String(value);
    parent.append(element);
    return element;
  }

  function renderRecall(index) {
    const target = byId("recallResult");
    const trace = recallTraces[index];
    if (!target || !trace) {
      return;
    }
    target.replaceChildren();
    appendText(
      target,
      "p",
      "inventory-recall-summary",
      `${trace.material_name} lot ${trace.lot_number} was issued to ${trace.batches.length} production batch(es).`,
    );
    trace.batches.forEach((batch) => {
      const section = document.createElement("section");
      section.className = "inventory-recall-batch";
      appendText(section, "strong", "", `${batch.run_number} · ${batch.product_name}`);
      appendText(
        section,
        "small",
        "",
        `${(batch.lot_quantity_milliunits / 1000).toLocaleString("en-IN")} ${trace.unit} used · ${batch.good_packets.toLocaleString("en-IN")} good packets recorded · ${batch.produced_at.slice(0, 16).replace("T", " ")}`,
      );
      appendText(
        section,
        "small",
        "",
        `Current product stock: ${batch.current_product_balance_packets.toLocaleString("en-IN")} packets (product-level balance, not batch-specific).`,
      );
      if (batch.customers.length) {
        const list = document.createElement("ul");
        batch.customers.forEach((customer) => {
          const item = document.createElement("li");
          item.textContent = customer.dispatch_quantity_ambiguous
            ? `${customer.customer_name} · ${customer.order_number} · product may be included; order dispatch does not identify product quantity`
            : `${customer.customer_name} · ${customer.order_number} · ${customer.dispatched_packets} packets dispatched`;
          list.append(item);
        });
        section.append(list);
      } else {
        appendText(section, "small", "inventory-no-dispatch", "No later dispatch record for this product was found.");
      }
      target.append(section);
    });
  }

  const recallSelect = byId("recallLot");
  if (recallSelect) {
    recallSelect.addEventListener("change", () => renderRecall(Number(recallSelect.value)));
    renderRecall(Number(recallSelect.value));
  }
})();
