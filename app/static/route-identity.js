function routeText(value) {
  return String(value ?? '').replace(/[&<>"']/g, char =>
    ({'&':'&amp;', '<':'&lt;', '>':'&gt;', '"':'&quot;', "'":'&#39;'}[char]));
}
function routeIdentity(code) {
  if (code == null || code === '') return '';
  const route = routeText(code);
  return `<span class="route-identity" data-route="${route}">${route}<small>線</small></span>`;
}
