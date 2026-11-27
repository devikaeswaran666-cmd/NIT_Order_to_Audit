(() => {
  const dataElement = document.getElementById("roleDashboardChartData");
  if (!dataElement) {
    return;
  }

  const charts = JSON.parse(dataElement.textContent || "[]");
  const chartInstances = [];

  function chartColors() {
    const dark = document.documentElement.dataset.theme === "dark";
    const root = getComputedStyle(document.documentElement);
    return {
      ink: dark ? "#dce5f5" : "#59627a",
      grid: dark ? "rgba(220, 229, 245, 0.1)" : "rgba(36, 75, 206, 0.08)",
      violet: root.getPropertyValue("--violet").trim(),
      cyan: root.getPropertyValue("--cosmic-cyan").trim(),
      teal: root.getPropertyValue("--teal").trim(),
    };
  }

  function showFallback(chart) {
    const fallback = document.getElementById(`${chart.id}Fallback`);
    if (fallback) {
      fallback.hidden = false;
    }
  }

  if (typeof Chart === "undefined") {
    charts.forEach(showFallback);
    return;
  }

  Chart.defaults.font.family = 'Inter, ui-sans-serif, system-ui, "Segoe UI", sans-serif';

  charts.forEach((chart) => {
    if (!Array.isArray(chart.labels) || chart.labels.length === 0) {
      return;
    }

    const canvas = document.getElementById(chart.id);
    if (!canvas) {
      return;
    }

    const colors = chartColors();
    const datasets =
      chart.format === "currency"
        ? [
            {
              label: "Invoiced sales",
              data: chart.values,
              borderColor: colors.violet,
              backgroundColor: "rgba(113, 60, 235, 0.12)",
              pointBackgroundColor: colors.violet,
              fill: true,
              tension: 0.32,
            },
          ]
        : [
            {
              label: "Planned packets",
              data: chart.planned,
              borderColor: colors.cyan,
              backgroundColor: "rgba(49, 217, 232, 0.16)",
              pointBackgroundColor: colors.cyan,
              tension: 0.32,
            },
            {
              label: "Good packets",
              data: chart.actual,
              borderColor: colors.teal,
              backgroundColor: "rgba(19, 201, 165, 0.16)",
              pointBackgroundColor: colors.teal,
              tension: 0.32,
            },
          ];

    chartInstances.push(
      new Chart(canvas, {
        type: "line",
        data: { labels: chart.labels, datasets },
        options: {
          responsive: true,
          maintainAspectRatio: false,
          interaction: { intersect: false, mode: "index" },
          plugins: {
            legend: {
              display: datasets.length > 1,
              labels: { color: colors.ink, usePointStyle: true, boxWidth: 7 },
            },
            tooltip: {
              callbacks: {
                label: (context) => {
                  if (chart.format === "currency") {
                    return `${context.dataset.label}: ${new Intl.NumberFormat("en-IN", {
                      style: "currency",
                      currency: "INR",
                      minimumFractionDigits: 2,
                    }).format(context.raw / 100)}`;
                  }
                  return `${context.dataset.label}: ${context.raw} packets`;
                },
              },
            },
          },
          scales: {
            x: {
              grid: { display: false },
              border: { display: false },
              ticks: { color: colors.ink, maxRotation: 0 },
            },
            y: {
              beginAtZero: true,
              grid: { color: colors.grid },
              border: { display: false },
              ticks: {
                color: colors.ink,
                callback: (value) =>
                  chart.format === "currency"
                    ? new Intl.NumberFormat("en-IN", {
                        style: "currency",
                        currency: "INR",
                        maximumFractionDigits: 0,
                      }).format(value / 100)
                    : value,
              },
            },
          },
        },
      }),
    );
  });

  if (chartInstances.length > 0) {
    const observer = new MutationObserver(() => {
      const colors = chartColors();
      chartInstances.forEach((chart) => {
        chart.options.plugins.legend.labels.color = colors.ink;
        chart.options.scales.x.ticks.color = colors.ink;
        chart.options.scales.y.ticks.color = colors.ink;
        chart.options.scales.y.grid.color = colors.grid;
        chart.update("none");
      });
    });
    observer.observe(document.documentElement, {
      attributes: true,
      attributeFilter: ["data-theme"],
    });
  }
})();
