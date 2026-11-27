(() => {
  const dataElement = document.getElementById("factoryOverviewChartData");
  if (!dataElement) return;

  const charts = JSON.parse(dataElement.textContent || "[]");
  const instances = [];
  const dark = () => document.documentElement.dataset.theme === "dark";
  const palette = () => ({
    ink: dark() ? "#dce5f5" : "#59627a",
    grid: dark() ? "rgba(220,229,245,.12)" : "rgba(36,75,206,.08)",
    violet: "#713ceb",
    cyan: "#31d9e8",
    teal: "#13c9a5",
    pink: "#e879c5",
  });

  if (typeof Chart === "undefined") {
    charts.forEach((chart) => {
      const fallback = document.getElementById(`${chart.id}Fallback`);
      if (fallback) fallback.hidden = false;
    });
    return;
  }

  charts.forEach((chart) => {
    const canvas = document.getElementById(chart.id);
    if (!canvas || !chart.labels.length) return;
    const colors = palette();
    const datasets = chart.format === "currency"
      ? [{
          label: "Invoiced sales",
          data: chart.values,
          borderColor: colors.violet,
          backgroundColor: "rgba(113,60,235,.16)",
          fill: true,
          tension: 0.32,
        }]
      : chart.format === "movement"
        ? [
            { label: "Receipt / output entries", data: chart.receipts, backgroundColor: colors.teal, borderRadius: 6 },
            { label: "Issue / dispatch entries", data: chart.issues, backgroundColor: colors.cyan, borderRadius: 6 },
          ]
        : [
            { label: "Planned packets", data: chart.planned, borderColor: colors.cyan, backgroundColor: "rgba(49,217,232,.16)", tension: 0.32 },
            { label: "Good packets", data: chart.actual, borderColor: colors.teal, backgroundColor: "rgba(19,201,165,.16)", tension: 0.32 },
          ];

    instances.push(new Chart(canvas, {
      type: chart.format === "movement" ? "bar" : "line",
      data: { labels: chart.labels, datasets },
      options: {
        responsive: true,
        maintainAspectRatio: false,
        interaction: { intersect: false, mode: "index" },
        plugins: {
          legend: { display: datasets.length > 1, labels: { color: colors.ink, usePointStyle: true, boxWidth: 7 } },
          tooltip: {
            callbacks: {
              label: (context) => {
                if (chart.format !== "currency") return `${context.dataset.label}: ${context.raw}`;
                return `${context.dataset.label}: ${new Intl.NumberFormat("en-IN", {
                  style: "currency", currency: "INR", maximumFractionDigits: 0,
                }).format(context.raw / 100)}`;
              },
            },
          },
        },
        scales: {
          x: { stacked: chart.format === "movement", grid: { display: false }, border: { display: false }, ticks: { color: colors.ink, maxRotation: 0 } },
          y: {
            stacked: chart.format === "movement",
            beginAtZero: true,
            grid: { color: colors.grid },
            border: { display: false },
            ticks: {
              color: colors.ink,
              callback: (value) => chart.format === "currency"
                ? new Intl.NumberFormat("en-IN", { style: "currency", currency: "INR", maximumFractionDigits: 0 }).format(value / 100)
                : value,
            },
          },
        },
      },
    }));
  });

  new MutationObserver(() => {
    const colors = palette();
    instances.forEach((chart) => {
      chart.options.plugins.legend.labels.color = colors.ink;
      chart.options.scales.x.ticks.color = colors.ink;
      chart.options.scales.y.ticks.color = colors.ink;
      chart.options.scales.y.grid.color = colors.grid;
      chart.update("none");
    });
  }).observe(document.documentElement, { attributes: true, attributeFilter: ["data-theme"] });
})();
