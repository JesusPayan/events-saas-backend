// EasiAcc Web — mejoras progresivas. La página y el formulario funcionan sin JavaScript.
(function () {
  'use strict';
  var $ = function (sel, root) { return (root || document).querySelector(sel); };
  var $$ = function (sel, root) { return Array.prototype.slice.call((root || document).querySelectorAll(sel)); };

  // Búsqueda y filtro por categoría en el catálogo.
  var filters = $('[data-js="filters"]');
  var catalog = $('[data-js="catalog"]');
  if (filters && catalog) {
    filters.hidden = false;
    var search = $('[data-js="search"]', filters);
    var empty = $('[data-js="empty"]');
    var category = '';
    var apply = function () {
      var q = (search.value || '').trim().toLowerCase();
      var shown = 0;
      $$('.card', catalog).forEach(function (card) {
        var ok = (!category || card.getAttribute('data-category') === category) &&
          (!q || card.getAttribute('data-name').indexOf(q) !== -1);
        card.hidden = !ok;
        if (ok) { shown++; }
      });
      if (empty) { empty.hidden = shown !== 0; }
    };
    search.addEventListener('input', apply);
    $$('.chip', filters).forEach(function (chip) {
      chip.addEventListener('click', function () {
        category = chip.getAttribute('data-cat');
        $$('.chip', filters).forEach(function (c) { c.classList.toggle('active', c === chip); });
        apply();
      });
    });
  }

  // «Agregar a mi cotización»: suma 1 a la cantidad del producto en el formulario.
  $$('.add-item').forEach(function (btn) {
    btn.addEventListener('click', function () {
      var input = document.querySelector('input[name="qty_' + btn.getAttribute('data-item') + '"]');
      if (!input) { return; }
      var max = parseInt(input.max || '10000', 10);
      input.value = Math.min((parseInt(input.value || '0', 10) || 0) + 1, max);
      input.closest('.pick').classList.add('selected');
      btn.textContent = 'Agregado (' + input.value + ')';
    });
  });

  // Galería ampliada.
  var lightbox = $('[data-js="lightbox"]');
  if (lightbox && typeof lightbox.showModal === 'function') {
    $$('[data-js="shot"]').forEach(function (shot) {
      shot.addEventListener('click', function (ev) {
        ev.preventDefault();
        $('img', lightbox).src = shot.href;
        $('img', lightbox).alt = shot.getAttribute('data-caption') || '';
        $('p', lightbox).textContent = shot.getAttribute('data-caption') || '';
        lightbox.showModal();
      });
    });
    $('.lb-close', lightbox).addEventListener('click', function () { lightbox.close(); });
    lightbox.addEventListener('click', function (ev) { if (ev.target === lightbox) { lightbox.close(); } });
  }

  // Validación básica antes de enviar (el servidor valida todo de nuevo).
  var form = $('[data-js="quote-form"]');
  if (form) {
    form.addEventListener('submit', function (ev) {
      var name = form.elements.full_name.value.trim();
      var contact = ['email', 'phone', 'whatsapp'].some(function (k) { return form.elements[k].value.trim(); });
      var privacy = form.elements.privacy_accepted.checked;
      var msg = !name ? 'Escribe tu nombre.' : !contact ? 'Escribe al menos un medio de contacto.' :
        !privacy ? 'Debes aceptar el aviso de privacidad.' : '';
      if (msg) {
        ev.preventDefault();
        var box = form.querySelector('.notice.error') || document.createElement('div');
        box.className = 'notice error';
        box.setAttribute('role', 'alert');
        box.textContent = msg;
        form.insertBefore(box, form.firstChild);
        return;
      }
      var btn = form.querySelector('button[type="submit"]');
      btn.disabled = true;
      btn.textContent = 'Enviando…';
    });
  }
})();
