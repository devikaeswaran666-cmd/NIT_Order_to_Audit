(() => {
  const filter = document.querySelector("[data-workspace-filter]");
  const body = document.querySelector("[data-workspace-rows]");
  const empty = document.querySelector("[data-filter-empty]");
  if (!filter || !body) return;

  filter.addEventListener("input", () => {
    const query = filter.value.trim().toLocaleLowerCase();
    let visibleRows = 0;
    body.querySelectorAll("tr").forEach((row) => {
      const matches = row.textContent.toLocaleLowerCase().includes(query);
      row.hidden = !matches;
      if (matches) visibleRows += 1;
    });
    if (empty) empty.hidden = visibleRows !== 0;
  });
})();
