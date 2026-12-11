// The HQ selects on the opportunity setup form (create and edit): HQ server -> API key -> Learn/Deliver domain ->
// Learn/Deliver app. Each select reloads over htmx when the one before it changes (see OpportunityInitForm).

// The selects others depend on. Refilling one over htmx doesn't fire `change`, so without this a new HQ server or
// API key would leave the domains and apps below it showing choices from the old one.
const PARENT_SELECT_IDS = new Set([
  'id_api_key',
  'id_learn_app_domain',
  'id_deliver_app_domain',
]);

document.addEventListener('htmx:afterSwap', (event) => {
  const select = event.detail.target;
  if (PARENT_SELECT_IDS.has(select.id)) {
    select.dispatchEvent(new Event('change', { bubbles: true }));
  }
});

// The Learn domains load when the API key changes, which may have happened before the toggle was turned on, or not
// at all on the Edit page, where the key is already set. Load them when the toggle turns on and none is chosen.
document.addEventListener('change', (event) => {
  if (event.target.id !== 'id_uses_learn_app' || !event.target.checked) {
    return;
  }
  const learnDomain = document.getElementById('id_learn_app_domain');
  const apiKey = document.getElementById('id_api_key');
  if (learnDomain && !learnDomain.value && apiKey?.value) {
    window.htmx.trigger(learnDomain, 'load-options');
  }
});
