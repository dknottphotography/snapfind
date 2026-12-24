// Offline page behaviour (external file so CSP script-src 'self'
// needs no inline script). Cached by the service worker allowlist.
document.getElementById("retry")?.addEventListener("click", function () {
  window.location.reload();
});
window.addEventListener("online", function () {
  window.location.reload();
});
