;(function () {
  try {
    var theme = localStorage.getItem("crashproof-theme")
    if (theme === "light" || theme === "dark") {
      document.documentElement.setAttribute("data-theme", theme)
    }
  } catch (error) {
    /* theme is cosmetic; ignore storage failures */
  }
})()
