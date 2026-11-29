/* Owner settings: the opening hours are only editable when they are enforced. */
(() => {
  const box = document.querySelector('[name="enforce_hours"]');
  const hours = document.querySelector('[data-hours]');
  const sync = () => { hours.inert = !box.checked; };   // inert fields are still submitted
  box.addEventListener('change', sync); sync();
})();
