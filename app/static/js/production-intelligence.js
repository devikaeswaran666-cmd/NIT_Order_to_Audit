(() => {
  const root = document.getElementById("productionIntelligence");
  if (!root) {
    return;
  }

  const csrfToken = document.querySelector('meta[name="csrf-token"]')?.content || "";
  const catalogElement = document.getElementById("productionBomCatalog");
  const catalog = JSON.parse(catalogElement?.textContent || "[]");
  const materialCatalogElement = document.getElementById("productionMaterialCatalog");
  const materialCatalog = JSON.parse(materialCatalogElement?.textContent || "[]");

  function byId(id) {
    return document.getElementById(id);
  }

  function appendText(parent, tag, className, value) {
    const element = document.createElement(tag);
    if (className) {
      element.className = className;
    }
    element.textContent = String(value);
    parent.append(element);
    return element;
  }

  function formatMoney(paise) {
    return new Intl.NumberFormat("en-IN", {
      style: "currency",
      currency: "INR",
      minimumFractionDigits: 2,
    }).format(Number(paise || 0) / 100);
  }

  function formatQuantity(milliunits) {
    return new Intl.NumberFormat("en-IN", {
      maximumFractionDigits: 3,
    }).format(Number(milliunits || 0) / 1000);
  }

  function showFeedback(element, message, isError = false) {
    if (!element) {
      return;
    }
    element.textContent = message;
    element.classList.toggle("is-error", isError);
  }

  async function postJson(url, payload) {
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
      throw new Error(result.error || "The request could not be completed.");
    }
    return result;
  }

  function renderMaterialRows(parent, materials) {
    parent.replaceChildren();
    materials.forEach((material) => {
      const row = document.createElement("div");
      row.className = "simulation-material-row";
      const detail = document.createElement("span");
      detail.className = "simulation-material-detail";
      appendText(detail, "strong", "", material.name);
      appendText(
        detail,
        "small",
        "",
        `Required ${material.required} · ledger balance ${material.balance} · projected ${material.projected}`,
      );
      row.append(detail);
      appendText(
        row,
        "span",
        material.sufficient ? "availability-tag available" : "availability-tag short",
        material.sufficient ? "Available" : "Short",
      );
      parent.append(row);
    });
  }

  const simulationForm = byId("bomSimulationForm");
  const simulationResult = byId("bomSimulationResult");
  const simulationUrl = byId("productionApiUrl")?.value;
  if (simulationForm && simulationResult && simulationUrl) {
    simulationForm.addEventListener("submit", async (event) => {
      event.preventDefault();
      const submit = simulationForm.querySelector('button[type="submit"]');
      submit.disabled = true;
      simulationResult.hidden = false;
      simulationResult.classList.remove("is-error");
      simulationResult.textContent = "Scaling the active recipe and checking material ledger balances…";
      try {
        const result = await postJson(
          simulationUrl,
          Object.fromEntries(new FormData(simulationForm)),
        );
        simulationResult.replaceChildren();
        const heading = document.createElement("div");
        heading.className = "simulation-result-heading";
        appendText(
          heading,
          "strong",
          "",
          `${result.product} · ${result.target_packets.toLocaleString("en-IN")} good packets`,
        );
        appendText(
          heading,
          "span",
          result.all_materials_available ? "availability-tag available" : "availability-tag short",
          result.all_materials_available ? "Ledger stock covers estimate" : "Material shortage",
        );
        simulationResult.append(heading);
        appendText(
          simulationResult,
          "p",
          "simulation-basis",
          `${result.bom_version ? `Approved recipe v${result.bom_version}` : "Legacy recipe"} · scaled from ${result.bom_basis_packets.toLocaleString("en-IN")} packets.`,
        );
        const grid = document.createElement("div");
        grid.className = "simulation-cost-grid";
        [
          ["Materials", result.estimated_material_cost_paise],
          ["Labour estimate", result.estimated_labour_cost_paise],
          ["Gas and power estimate", result.estimated_utilities_cost_paise],
          ["Total estimate", result.estimated_total_cost_paise],
          ["Per target packet", result.estimated_cost_per_packet_paise],
        ].forEach(([label, amount]) => {
          const item = document.createElement("div");
          appendText(item, "small", "", label);
          appendText(item, "strong", "", formatMoney(amount));
          grid.append(item);
        });
        simulationResult.append(grid);
        const list = document.createElement("div");
        list.className = "simulation-material-list";
        renderMaterialRows(list, result.materials);
        simulationResult.append(list);
        appendText(
          simulationResult,
          "p",
          "production-method-note",
          result.historical_cost_batches
            ? `Labour and utilities per packet are historical averages from ${result.historical_cost_batches} recent batch(es). This is a forecast and does not reserve stock.`
            : "No batch cost history exists: labour and utilities are estimated as ₹0 until actual costs are recorded. Forecast only; stock is not reserved.",
        );
      } catch (error) {
        simulationResult.replaceChildren();
        simulationResult.classList.add("is-error");
        appendText(
          simulationResult,
          "strong",
          "",
          error instanceof Error ? error.message : "The simulation failed.",
        );
      } finally {
        submit.disabled = false;
      }
    });
  }

  const decisionForm = byId("decisionLabForm");
  const decisionResult = byId("decisionLabResult");
  const decisionUrl = byId("decisionLabApiUrl")?.value;
  if (decisionForm && decisionResult && decisionUrl) {
    decisionForm.addEventListener("submit", async (event) => {
      event.preventDefault();
      const productId = byId("decisionProduct").value;
      const scenarios = [];
      for (let index = 1; index <= 3; index += 1) {
        const packetsInput = byId(`scenarioPackets${index}`);
        const name = byId(`scenarioName${index}`).value.trim();
        if (!packetsInput.value.trim()) {
          continue;
        }
        scenarios.push({ name, packets: packetsInput.value });
      }
      const submit = decisionForm.querySelector('button[type="submit"]');
      submit.disabled = true;
      decisionResult.hidden = false;
      decisionResult.classList.remove("is-error");
      decisionResult.textContent = "Comparing recipe requirements, historical yield, and cost…";
      try {
        const result = await postJson(decisionUrl, {
          product_id: productId,
          scenarios,
        });
        decisionResult.replaceChildren();
        appendText(
          decisionResult,
          "p",
          "simulation-basis",
          `${result.product} · Forecast basis: ${result.forecast_basis}.`,
        );
        const cards = document.createElement("div");
        cards.className = "decision-result-grid";
        result.scenarios.forEach((scenario) => {
          const card = document.createElement("article");
          card.className = "decision-result-card";
          appendText(card, "strong", "decision-card-title", scenario.name);
          appendText(
            card,
            "small",
            "",
            `${scenario.planned_packets.toLocaleString("en-IN")} planned · ${scenario.expected_good_packets.toLocaleString("en-IN")} expected good · ${scenario.expected_damaged_packets.toLocaleString("en-IN")} expected damaged`,
          );
          appendText(
            card,
            "span",
            "",
            `Estimated total ${formatMoney(scenario.total_cost_paise)}`,
          );
          appendText(
            card,
            "span",
            "",
            `Per expected good packet ${formatMoney(scenario.cost_per_expected_good_packet_paise)}`,
          );
          appendText(
            card,
            "span",
            scenario.materials_available ? "availability-tag available" : "availability-tag short",
            scenario.materials_available ? "Materials available" : "Material shortage",
          );
          const materials = document.createElement("ul");
          materials.className = "decision-material-list";
          scenario.materials.forEach((material) => {
            appendText(
              materials,
              "li",
              "",
              `${material.name}: ${material.required} required · ${material.balance} ledger`,
            );
          });
          card.append(materials);
          cards.append(card);
        });
        decisionResult.append(cards);
        appendText(
          decisionResult,
          "p",
          "production-method-note",
          `Historical baseline: ${result.historical_batches} batch(es) · ${
            result.historical_yield_percent === null
              ? "no yield baseline"
              : `${result.historical_yield_percent}% yield`
          }. No scenario reserves materials or creates a production run.`,
        );
      } catch (error) {
        decisionResult.replaceChildren();
        decisionResult.classList.add("is-error");
        appendText(
          decisionResult,
          "strong",
          "",
          error instanceof Error ? error.message : "The comparison failed.",
        );
      } finally {
        submit.disabled = false;
      }
    });
  }

  const runProduct = byId("runProduct");
  const materialInputArea = byId("actualMaterialInputs");
  if (runProduct && materialInputArea) {
    const runFields = [
      byId("runExpected"),
      byId("runGood"),
      byId("runDamaged"),
      byId("runLabour"),
      byId("runUtilities"),
    ];

    function renderRunInputs() {
      const product = catalog.find(
        (item) => String(item.product_id) === runProduct.value,
      );
      materialInputArea.replaceChildren();
      if (!product || !product.items.length) {
        runFields.forEach((field) => {
          if (field) {
            field.disabled = true;
          }
        });
        appendText(
          materialInputArea,
          "div",
          "production-empty",
          product
            ? "This product has no active BOM. Configure a recipe before recording production."
            : "Choose a product with an active BOM to enter actual consumption.",
        );
        return;
      }
      runFields.forEach((field) => {
        if (field) {
          field.disabled = false;
        }
      });
      byId("runExpected").value = product.base_packets;
      const heading = appendText(
        materialInputArea,
        "strong",
        "actual-material-heading",
        "Actual material consumption",
      );
      heading.id = "actualMaterialHeading";
      product.items.forEach((material) => {
        const row = document.createElement("div");
        row.className = "actual-material-row";
        const label = appendText(
          row,
          "label",
          "",
          `${material.name} · planned ${material.planned_quantity} ${material.unit}`,
        );
        const input = document.createElement("input");
        input.className = "form-control";
        input.type = "number";
        input.min = "0";
        input.step = "0.001";
        input.required = true;
        input.value = material.planned_quantity;
        input.dataset.materialId = String(material.material_id);
        input.setAttribute("aria-label", `Actual ${material.name} consumption in ${material.unit}`);
        label.htmlFor = `actualMaterial${material.material_id}`;
        input.id = label.htmlFor;
        row.append(input);
        appendText(
          row,
          "small",
          "material-price-hint",
          `${formatMoney(material.unit_cost_paise)} / ${material.unit} current standard cost`,
        );
        materialInputArea.append(row);
      });
    }

    runProduct.addEventListener("change", renderRunInputs);
  }

  const runForm = byId("productionRunForm");
  const runFeedback = byId("productionRunFeedback");
  const runUrl = byId("productionRunApiUrl")?.value;
  let pendingRunId = null;
  function createRunId() {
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
  if (runForm && runFeedback && runUrl) {
    runForm.addEventListener("submit", async (event) => {
      event.preventDefault();
      if (!window.confirm("Save this actual production batch and post material issues and finished output to the stock ledgers?")) {
        return;
      }
      const submit = runForm.querySelector('button[type="submit"]');
      submit.disabled = true;
      if (!pendingRunId) {
        pendingRunId = createRunId();
      }
      showFeedback(runFeedback, "Saving the batch and applying stock ledger transactions…");
      try {
        const materials = Array.from(
          runForm.querySelectorAll("[data-material-id]"),
          (input) => ({
            material_id: input.dataset.materialId,
            quantity: input.value,
          }),
        );
        const result = await postJson(runUrl, {
          client_run_id: pendingRunId,
          product_id: runProduct.value,
          expected_good_packets: byId("runExpected").value,
          actual_good_packets: byId("runGood").value,
          damaged_packets: byId("runDamaged").value,
          labour_cost: byId("runLabour").value,
          utilities_cost: byId("runUtilities").value,
          materials,
        });
        pendingRunId = null;
        showFeedback(runFeedback, `${result.run_number} recorded; stock ledgers updated.`);
        window.location.assign(`${window.location.pathname}?run=${result.id}#consumptionFingerprint`);
      } catch (error) {
        showFeedback(
          runFeedback,
          error instanceof Error ? error.message : "The batch could not be saved.",
          true,
        );
      } finally {
        submit.disabled = false;
      }
    });
  }

  const wasteForm = byId("wasteEntryForm");
  const wasteFeedback = byId("wasteEntryFeedback");
  const wasteUrl = byId("wasteReasonApiUrl")?.value;
  if (wasteForm && wasteFeedback && wasteUrl) {
    wasteForm.addEventListener("submit", async (event) => {
      event.preventDefault();
      const submit = wasteForm.querySelector('button[type="submit"]');
      submit.disabled = true;
      showFeedback(wasteFeedback, "Recording the batch waste reason…");
      try {
        const formData = new FormData(wasteForm);
        await postJson(wasteUrl, Object.fromEntries(formData));
        showFeedback(wasteFeedback, "Waste reason recorded and added to the audit trail.");
        window.location.reload();
      } catch (error) {
        showFeedback(
          wasteFeedback,
          error instanceof Error ? error.message : "The waste reason could not be recorded.",
          true,
        );
      } finally {
        submit.disabled = false;
      }
    });
  }

  const versionForm = byId("bomVersionForm");
  const versionMaterialList = byId("bomVersionMaterialList");
  const versionFeedback = byId("bomVersionFeedback");
  const versionUrl = byId("bomVersionApiUrl")?.value;
  const allMaterialOptions = materialCatalog.map((item) => ({
    id: String(item.id),
    label: `${item.name} · ${item.unit}`,
  }));

  function addBomMaterialRow() {
    if (!versionMaterialList || allMaterialOptions.length === 0) {
      return;
    }
    const row = document.createElement("div");
    row.className = "bom-editor-row";
    const select = document.createElement("select");
    select.className = "form-select";
    select.required = true;
    select.setAttribute("aria-label", "Recipe raw material");
    const placeholder = document.createElement("option");
    placeholder.value = "";
    placeholder.textContent = "Choose a material";
    select.append(placeholder);
    allMaterialOptions.forEach((material) => {
      const option = document.createElement("option");
      option.value = material.id;
      option.textContent = material.label;
      select.append(option);
    });
    row.append(select);
    const quantity = document.createElement("input");
    quantity.className = "form-control";
    quantity.type = "number";
    quantity.min = "0.001";
    quantity.step = "0.001";
    quantity.required = true;
    quantity.placeholder = "Quantity per recipe";
    quantity.setAttribute("aria-label", "Planned quantity per recipe batch");
    row.append(quantity);
    const remove = document.createElement("button");
    remove.type = "button";
    remove.className = "btn bom-remove-row";
    remove.textContent = "Remove";
    remove.setAttribute("aria-label", "Remove recipe material row");
    remove.addEventListener("click", () => row.remove());
    row.append(remove);
    versionMaterialList.append(row);
  }

  const addMaterialButton = byId("addBomMaterialRow");
  if (addMaterialButton) {
    addMaterialButton.addEventListener("click", addBomMaterialRow);
  }
  if (versionForm && versionMaterialList && versionUrl) {
    versionForm.addEventListener("submit", async (event) => {
      event.preventDefault();
      const rows = Array.from(versionMaterialList.querySelectorAll(".bom-editor-row"));
      if (rows.length === 0) {
        showFeedback(versionFeedback, "Add at least one recipe material.", true);
        return;
      }
      const materials = rows.map((row) => ({
        material_id: row.querySelector("select").value,
        quantity: row.querySelector('input[type="number"]').value,
      }));
      const submit = versionForm.querySelector('button[type="submit"]');
      submit.disabled = true;
      showFeedback(versionFeedback, "Saving the recipe as a draft for independent review…");
      try {
        const result = await postJson(versionUrl, {
          product_id: byId("versionProduct").value,
          expected_good_packets: byId("versionExpected").value,
          notes: byId("versionNotes").value,
          materials,
        });
        showFeedback(versionFeedback, `Recipe version draft ${result.id} saved.`);
        window.location.reload();
      } catch (error) {
        showFeedback(
          versionFeedback,
          error instanceof Error ? error.message : "The recipe draft could not be saved.",
          true,
        );
      } finally {
        submit.disabled = false;
      }
    });
  }

  const reviewUrlTemplate = byId("bomReviewApiUrlTemplate")?.value;
  if (reviewUrlTemplate) {
    document.querySelectorAll("[data-review-version]").forEach((button) => {
      button.addEventListener("click", async () => {
        const decision = button.dataset.decision;
        if (!window.confirm(`${decision === "approve" ? "Approve and activate" : "Reject"} this BOM version?`)) {
          return;
        }
        const reviewNote = window.prompt("Optional review note (maximum 500 characters):", "");
        if (reviewNote === null) {
          return;
        }
        button.disabled = true;
        const reviewUrl = reviewUrlTemplate.replace(/\/0\/review$/, `/${button.dataset.reviewVersion}/review`);
        try {
          await postJson(reviewUrl, {
            decision,
            review_note: reviewNote.slice(0, 500),
          });
          window.location.reload();
        } catch (error) {
          window.alert(error instanceof Error ? error.message : "Recipe review failed.");
          button.disabled = false;
        }
      });
    });
  }

  const optionalScenario = document.querySelector("[data-optional-scenario]");
  if (optionalScenario) {
    const optionalInputs = document.querySelectorAll("[data-optional-scenario]");
    optionalInputs.forEach((input) => {
      input.required = false;
    });
  }
})();
