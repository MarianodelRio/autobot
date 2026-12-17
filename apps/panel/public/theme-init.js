try {
  if (localStorage.getItem("autobot_panel_theme") === "light") {
    document.documentElement.classList.remove("dark");
  }
} catch {}
