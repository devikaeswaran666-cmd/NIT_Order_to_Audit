(() => {
  const missionInputs = Array.from(document.querySelectorAll(".quest-checkbox"));
  const progressBar = document.getElementById("questProgressBar");
  const progressTrack = document.querySelector(".quest-progress");
  const xpLabel = document.getElementById("questXp");
  const countLabel = document.getElementById("questCount");
  const message = document.getElementById("questMessage");
  const resetButton = document.getElementById("resetQuest");
  const storageKey = "orderAudit.factoryQuest.v1";
  const missionFeedback = {
    yield: "Exactly: the batch is 12 packets short, a 6% yield variance.",
    oil: "Right: actual use was 0.5 L over plan, which is 5%.",
    stock: "Good catch: 120 needed minus 88 available means 32 packets short.",
  };
  let completedMissions = new Set();
  let storageAvailable = true;

  function saveProgress() {
    try {
      localStorage.setItem(storageKey, JSON.stringify(Array.from(completedMissions)));
    } catch (_error) {
      storageAvailable = false;
      message.textContent =
        "Your browser blocked saving progress. You can still play this quest until you leave the page.";
    }
  }

  function updateProgress() {
    const total = missionInputs.length;
    const completed = completedMissions.size;
    const percent = total ? Math.round((completed / total) * 100) : 0;

    progressBar.style.width = `${percent}%`;
    progressTrack.setAttribute("aria-valuenow", String(percent));
    xpLabel.textContent = `${completed * 50} XP`;
    countLabel.textContent = `${completed} of ${total} missions`;

    missionInputs.forEach((input) => {
      const row = input.closest(".quest-mission");
      const isComplete = completedMissions.has(input.dataset.mission);
      input.checked = isComplete;
      row.classList.toggle("mission-complete", isComplete);
      row.querySelector(".mission-points").textContent = isComplete
        ? "✓ Complete"
        : "+50 XP";
    });

    if (completed === total && total > 0) {
      message.textContent = "Quest complete! You spotted the yield gap, oil variance and dispatch shortage.";
    }
  }

  try {
    const savedMissions = JSON.parse(localStorage.getItem(storageKey) || "[]");
    if (Array.isArray(savedMissions)) {
      const knownIds = new Set(missionInputs.map((input) => input.dataset.mission));
      completedMissions = new Set(
        savedMissions.filter((missionId) => knownIds.has(missionId)),
      );
    }
  } catch (_error) {
    storageAvailable = false;
    message.textContent =
      "Your browser blocked saved progress. The quest is still playable until you leave the page.";
  }

  missionInputs.forEach((input) => {
    input.addEventListener("change", () => {
      if (input.checked) {
        completedMissions.add(input.dataset.mission);
        message.textContent = missionFeedback[input.dataset.mission];
      } else {
        completedMissions.delete(input.dataset.mission);
        message.textContent = "Mission reopened. You can try it again whenever you're ready.";
      }

      updateProgress();
      if (storageAvailable) {
        saveProgress();
      }
    });
  });

  resetButton.addEventListener("click", () => {
    completedMissions.clear();
    updateProgress();
    message.textContent = "Missions reset. Ready for another round?";
    if (storageAvailable) {
      saveProgress();
    }
  });

  updateProgress();

  const chartCanvas = document.getElementById("productionChart");
  const fallback = document.getElementById("productionFallback");
  if (typeof Chart !== "undefined" && chartCanvas) {
    const palette = () => {
      const root = getComputedStyle(document.documentElement);
      const dark = document.documentElement.dataset.theme === "dark";
      return {
        ink: dark ? "#dce5f5" : "#718096",
        grid: dark ? "rgba(220, 229, 245, 0.12)" : "#e8eaf3",
        violet: root.getPropertyValue("--violet").trim(),
        gold: root.getPropertyValue("--starlight").trim(),
      };
    };
    const colors = palette();
    const productionChart = new Chart(chartCanvas, {
      type: "bar",
      data: {
        labels: ["Planned", "Good packets", "Damaged pouches"],
        datasets: [
          {
            data: [200, 188, 6],
            backgroundColor: [
              "rgba(49, 217, 232, 0.5)",
              colors.violet,
              colors.gold,
            ],
            borderRadius: 9,
            borderSkipped: false,
            maxBarThickness: 54,
          },
        ],
      },
      options: {
        maintainAspectRatio: false,
        plugins: {
          legend: { display: false },
          tooltip: {
            callbacks: {
              label: (context) => `${context.raw} ${context.dataIndex === 2 ? "pouches" : "packets"}`,
            },
          },
        },
        scales: {
          x: {
            grid: { display: false },
            border: { display: false },
            ticks: { color: colors.ink, font: { family: "Inter, sans-serif", size: 11 } },
          },
          y: {
            beginAtZero: true,
            max: 220,
            ticks: { stepSize: 50, color: colors.ink, font: { size: 10 } },
            grid: { color: colors.grid, drawBorder: false },
            border: { display: false, dash: [4, 4] },
          },
        },
      },
    });
    const themeObserver = new MutationObserver(() => {
      const nextColors = palette();
      productionChart.data.datasets[0].backgroundColor = [
        "rgba(49, 217, 232, 0.5)",
        nextColors.violet,
        nextColors.gold,
      ];
      productionChart.options.scales.x.ticks.color = nextColors.ink;
      productionChart.options.scales.y.ticks.color = nextColors.ink;
      productionChart.options.scales.y.grid.color = nextColors.grid;
      productionChart.update("none");
    });
    themeObserver.observe(document.documentElement, {
      attributes: true,
      attributeFilter: ["data-theme"],
    });
    fallback.hidden = true;
  }
})();
