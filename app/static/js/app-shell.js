(() => {
  const root = document.documentElement;
  const themeColor = document.querySelector('meta[name="theme-color"]');
  const themeButtons = document.querySelectorAll(".theme-toggle");
  const sidebar = document.getElementById("appSidebar");
  const collapseButton = document.getElementById("sidebarCollapse");
  const mobileToggle = document.getElementById("mobileNavToggle");
  const body = document.body;
  const themeKey = "orderAudit.theme.v1";
  const sidebarKey = "orderAudit.sidebarCollapsed.v1";
  const noticeKey = "orderAudit.learningNoticeRead.v1";

  function applyTheme(theme) {
    const dark = theme === "dark";
    root.dataset.theme = dark ? "dark" : "light";
    if (themeColor) {
      themeColor.content = dark ? "#080b1c" : "#f6f8fc";
    }
    themeButtons.forEach((button) => {
      button.setAttribute(
        "aria-label",
        dark ? "Switch to light mode" : "Switch to dark mode",
      );
      button.setAttribute(
        "title",
        dark ? "Switch to light mode" : "Switch to dark mode",
      );
      const icon = button.querySelector("i");
      if (icon) {
        icon.className = dark ? "bi bi-sun" : "bi bi-moon-stars";
      }
    });
  }

  let savedTheme = "light";
  try {
    savedTheme = localStorage.getItem(themeKey) === "dark" ? "dark" : "light";
  } catch (_error) {
    savedTheme = "light";
  }
  applyTheme(savedTheme);

  themeButtons.forEach((button) => {
    button.addEventListener("click", () => {
      const nextTheme = root.dataset.theme === "dark" ? "light" : "dark";
      applyTheme(nextTheme);
      try {
        localStorage.setItem(themeKey, nextTheme);
      } catch (_error) {
        button.title = `${nextTheme === "dark" ? "Dark" : "Light"} mode for this page only`;
      }
    });
  });

  function isMobile() {
    return window.matchMedia("(max-width: 800px)").matches;
  }

  function setMobileNavOpen(open) {
    body.classList.toggle("mobile-nav-open", open);
    if (mobileToggle) {
      mobileToggle.setAttribute("aria-expanded", String(open));
      mobileToggle.setAttribute(
        "aria-label",
        open ? "Close navigation" : "Open navigation",
      );
      const icon = mobileToggle.querySelector("i");
      if (icon) {
        icon.className = open ? "bi bi-x-lg" : "bi bi-list";
      }
    }
  }

  if (sidebar && collapseButton) {
    try {
      body.classList.toggle(
        "sidebar-collapsed",
        localStorage.getItem(sidebarKey) === "true" && !isMobile(),
      );
    } catch (_error) {
      body.classList.remove("sidebar-collapsed");
    }

    collapseButton.setAttribute(
      "aria-pressed",
      String(body.classList.contains("sidebar-collapsed")),
    );
    collapseButton.addEventListener("click", () => {
      if (isMobile()) {
        return;
      }
      const collapsed = body.classList.toggle("sidebar-collapsed");
      collapseButton.setAttribute("aria-pressed", String(collapsed));
      collapseButton.setAttribute(
        "aria-label",
        collapsed ? "Expand sidebar" : "Collapse sidebar",
      );
      collapseButton.title = collapsed ? "Expand sidebar" : "Collapse sidebar";
      try {
        localStorage.setItem(sidebarKey, String(collapsed));
      } catch (_error) {
        collapseButton.title = "Sidebar collapsed for this page only";
      }
    });
  }

  if (sidebar && mobileToggle) {
    mobileToggle.addEventListener("click", () => {
      setMobileNavOpen(!body.classList.contains("mobile-nav-open"));
    });

    sidebar.querySelectorAll(".side-link").forEach((link) => {
      link.addEventListener("click", () => {
        if (isMobile()) {
          setMobileNavOpen(false);
        }
      });
    });
  }

  body.addEventListener("click", (event) => {
    if (
      isMobile() &&
      body.classList.contains("mobile-nav-open") &&
      event.target === body
    ) {
      setMobileNavOpen(false);
    }
  });

  const notificationMenu = document.querySelector(".notifications-menu");
  const notificationDot = document.querySelector(".notification-dot");
  const learningUpdate = document.getElementById("learningUpdate");
  const emptyNotice = document.getElementById("notificationsEmpty");
  const markReadButton = document.getElementById("markUpdatesRead");

  function showReadState(read) {
    if (notificationDot) {
      notificationDot.hidden = read;
    }
    if (learningUpdate) {
      learningUpdate.hidden = read;
    }
    if (emptyNotice) {
      emptyNotice.hidden = !read;
    }
    if (markReadButton) {
      markReadButton.hidden = read;
    }
  }

  let noticeRead = false;
  try {
    noticeRead = localStorage.getItem(noticeKey) === "true";
  } catch (_error) {
    noticeRead = false;
  }
  showReadState(noticeRead);

  if (markReadButton) {
    markReadButton.addEventListener("click", () => {
      showReadState(true);
      if (notificationMenu) {
        notificationMenu.open = false;
      }
      try {
        localStorage.setItem(noticeKey, "true");
      } catch (_error) {
        markReadButton.title = "Marked read for this page only";
      }
    });
  }

  document.addEventListener("click", (event) => {
    document.querySelectorAll(".header-menu[open]").forEach((menu) => {
      if (!menu.contains(event.target)) {
        menu.open = false;
      }
    });
  });

  document.addEventListener("keydown", (event) => {
    if (event.key === "Escape") {
      document.querySelectorAll(".header-menu[open]").forEach((menu) => {
        menu.open = false;
      });
      setMobileNavOpen(false);
    }
  });

  window.addEventListener("resize", () => {
    if (!isMobile()) {
      setMobileNavOpen(false);
    } else {
      body.classList.remove("sidebar-collapsed");
    }
  });
})();
