(() => {
  const dataElement = document.getElementById("factoryChallenges");
  const lab = document.getElementById("factory-lab");
  if (!dataElement || !lab) {
    return;
  }

  const challenges = JSON.parse(dataElement.textContent);
  const list = document.getElementById("labChallenges");
  const categoryFilter = document.getElementById("labCategory");
  const searchInput = document.getElementById("labSearch");
  const progressBar = document.getElementById("labProgressBar");
  const progressTrack = document.querySelector(".lab-progress-track");
  const xpLabel = document.getElementById("labXp");
  const countLabel = document.getElementById("labCount");
  const messageLabel = document.getElementById("labMessage");
  const nextButton = document.getElementById("nextChallenge");
  const resetButton = document.getElementById("resetLab");
  const playerId = lab.dataset.playerId;
  const storageKey = `orderAudit.factoryLab.v1.${playerId}`;
  const completed = new Set();
  let storageAvailable = true;
  let storageNotice = "";

  function makeElement(tag, className, text) {
    const element = document.createElement(tag);
    if (className) {
      element.className = className;
    }
    if (text !== undefined) {
      element.textContent = text;
    }
    return element;
  }

  function createCard(challenge, index) {
    const card = makeElement("article", "lab-challenge");
    card.id = `lab-${challenge.id}`;
    card.dataset.challengeId = challenge.id;
    card.dataset.category = challenge.category;

    const top = makeElement("div", "lab-card-top");
    top.append(
      makeElement("span", "lab-card-category", challenge.category),
      makeElement("span", "lab-card-number", `CHALLENGE ${String(index + 1).padStart(2, "0")}`),
    );
    card.append(top);
    card.append(makeElement("h3", "lab-card-title", challenge.title));
    card.append(makeElement("p", "lab-card-question", challenge.question));

    const hint = makeElement("details", "lab-hint");
    hint.append(makeElement("summary", "", "Need a hint?"));
    hint.append(makeElement("p", "", challenge.hint));
    card.append(hint);

    const form = makeElement("form", "lab-answer-form");
    form.noValidate = true;
    const inputLabel = makeElement("label", "visually-hidden", `Your answer: ${challenge.title}`);
    const input = makeElement("input", "form-control form-control-sm lab-answer");
    input.type = "text";
    input.autocomplete = "off";
    input.placeholder = "Type your answer";
    input.setAttribute("aria-label", `Your answer: ${challenge.title}`);
    input.required = true;
    inputLabel.append(input);
    const button = makeElement("button", "btn btn-sm lab-check-button", "Check");
    button.type = "submit";
    form.append(inputLabel, button);
    card.append(form);

    const feedback = makeElement("p", "lab-feedback");
    feedback.hidden = true;
    feedback.setAttribute("aria-live", "polite");
    card.append(feedback);

    form.addEventListener("submit", (event) => {
      event.preventDefault();
      if (completed.has(challenge.id)) {
        return;
      }

      const answer = input.value.trim();
      if (!answer) {
        feedback.textContent = "Type an answer first, then check it.";
        feedback.className = "lab-feedback feedback-try";
        feedback.hidden = false;
        input.focus();
        return;
      }

      const normalizedAnswer = answer.toLowerCase().replace(/,/g, "").replace(/₹/g, "").replace(/%/g, "").trim();
      const isCorrect = challenge.answers.some((expected) => {
        const normalizedExpected = expected.toLowerCase().replace(/,/g, "").replace(/₹/g, "").replace(/%/g, "").trim();
        const enteredNumber = Number(normalizedAnswer);
        const expectedNumber = Number(normalizedExpected);
        if (Number.isFinite(enteredNumber) && Number.isFinite(expectedNumber)) {
          return Math.abs(enteredNumber - expectedNumber) < 0.000001;
        }
        return normalizedAnswer.replace(/\s+/g, " ") === normalizedExpected.replace(/\s+/g, " ");
      });

      feedback.hidden = false;
      if (!isCorrect) {
        feedback.textContent = "Not quite yet. Try again, or open the hint for a nudge.";
        feedback.className = "lab-feedback feedback-try";
        input.focus();
        return;
      }

      completed.add(challenge.id);
      input.disabled = true;
      button.disabled = true;
      button.textContent = "Solved";
      card.classList.add("lab-solved");
      feedback.textContent = `Correct! ${challenge.explanation}`;
      feedback.className = "lab-feedback feedback-correct";
      saveProgress();
      updateSummary();
    });

    if (completed.has(challenge.id)) {
      input.disabled = true;
      button.disabled = true;
      button.textContent = "Solved";
      card.classList.add("lab-solved");
      feedback.textContent = `Already solved. ${challenge.explanation}`;
      feedback.className = "lab-feedback feedback-correct";
      feedback.hidden = false;
    }

    return card;
  }

  function getVisibleCards() {
    const selectedCategory = categoryFilter.value;
    const searchTerm = searchInput.value.trim().toLowerCase();
    return challenges.filter((challenge) => {
      const categoryMatches = selectedCategory === "all" || challenge.category === selectedCategory;
      const searchMatches =
        !searchTerm ||
        `${challenge.title} ${challenge.question} ${challenge.category}`
          .toLowerCase()
          .includes(searchTerm);
      return categoryMatches && searchMatches;
    });
  }

  function renderCards() {
    const visibleChallenges = getVisibleCards();
    list.replaceChildren(...visibleChallenges.map(createCard));
    countLabel.textContent = `${visibleChallenges.length} of ${challenges.length} challenges shown`;
    if (visibleChallenges.length === 0) {
      list.append(
        makeElement(
          "p",
          "lab-empty",
          "No challenges match those filters. Try another topic or search.",
        ),
      );
    }
  }

  function updateSummary() {
    const solved = completed.size;
    const percent = challenges.length ? Math.round((solved / challenges.length) * 100) : 0;
    xpLabel.textContent = `${solved * 10} XP`;
    progressBar.style.width = `${percent}%`;
    progressTrack.setAttribute("aria-valuenow", String(percent));
    if (solved === challenges.length) {
      messageLabel.textContent = "Amazing work! You completed all 30 Factory Lab challenges.";
    } else {
      messageLabel.textContent = `${solved} completed · ${challenges.length - solved} to explore · 10 XP for each correct answer.`;
    }
    if (storageNotice) {
      messageLabel.textContent = storageNotice;
    }
  }

  function saveProgress() {
    try {
      localStorage.setItem(storageKey, JSON.stringify(Array.from(completed)));
    } catch (_error) {
      storageAvailable = false;
      storageNotice =
        "Progress is not being saved by this browser, but you can keep practicing on this page.";
      messageLabel.textContent = storageNotice;
    }
  }

  function loadProgress() {
    try {
      const saved = JSON.parse(localStorage.getItem(storageKey) || "[]");
      if (Array.isArray(saved)) {
        const knownIds = new Set(challenges.map((challenge) => challenge.id));
        saved
          .filter((challengeId) => knownIds.has(challengeId))
          .forEach((challengeId) => completed.add(challengeId));
      }
    } catch (_error) {
      storageAvailable = false;
      storageNotice =
        "Saved progress could not be read. You can still practice; new progress may not persist.";
      messageLabel.textContent = storageNotice;
    }
  }

  const categories = [...new Set(challenges.map((challenge) => challenge.category))];
  categories.forEach((category) => {
    const option = makeElement("option", "", category);
    option.value = category;
    categoryFilter.append(option);
  });

  categoryFilter.addEventListener("change", renderCards);
  searchInput.addEventListener("input", renderCards);

  nextButton.addEventListener("click", () => {
    const next = getVisibleCards().find((challenge) => !completed.has(challenge.id));
    if (!next) {
      messageLabel.textContent = "No unsolved challenge in this view. Change the topic or reset your progress.";
      return;
    }
    document.getElementById(`lab-${next.id}`)?.scrollIntoView({
      behavior: window.matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth",
      block: "center",
    });
    document.querySelector(`#lab-${next.id} .lab-answer`)?.focus({ preventScroll: true });
  });

  resetButton.addEventListener("click", () => {
    completed.clear();
    if (storageAvailable) {
      try {
        localStorage.removeItem(storageKey);
        storageNotice = "";
      } catch (_error) {
        storageAvailable = false;
        storageNotice =
          "This page was reset, but the browser could not clear saved progress. It may return after a reload.";
      }
    }
    renderCards();
    updateSummary();
    if (!storageNotice) {
      messageLabel.textContent =
        "Your Factory Lab progress has been reset. Try a challenge to earn XP.";
    }
  });

  loadProgress();
  renderCards();
  updateSummary();
})();
