'use strict';
const form = document.querySelector('#connection-form');
const input = document.querySelector('#server-url');
const error = document.querySelector('#error');
window.termoSettings.get().then((value) => { input.value = value || ''; input.focus(); });
form.addEventListener('submit', async (event) => {
  event.preventDefault();
  error.hidden = true;
  const button = form.querySelector('button');
  button.disabled = true;
  try {
    const result = await window.termoSettings.connect(input.value);
    if (!result.ok) { error.textContent = result.message; error.hidden = false; }
  } catch (_) { error.textContent = 'Не удалось сохранить адрес сервера.'; error.hidden = false; }
  finally { button.disabled = false; }
});
