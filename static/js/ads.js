(function () {
  var cards = document.querySelectorAll('[data-ad-impression]');
  if (!cards.length || !window.NAMVIBE_APP) return;
  var sent = {};
  function send(card) {
    var id = card.getAttribute('data-ad-impression');
    var placement = card.getAttribute('data-ad-placement');
    if (!id || sent[id + ':' + placement]) return;
    sent[id + ':' + placement] = true;
    fetch('/ads/' + encodeURIComponent(id) + '/impression', {
      method: 'POST', credentials: 'same-origin',
      headers: {'Content-Type': 'application/x-www-form-urlencoded', 'X-CSRF-Token': window.NAMVIBE_APP.CSRF_TOKEN},
      body: 'placement=' + encodeURIComponent(placement)
    }).catch(function () {});
  }
  if ('IntersectionObserver' in window) {
    var observer = new IntersectionObserver(function (entries) {
      entries.forEach(function (entry) { if (entry.isIntersecting) { send(entry.target); observer.unobserve(entry.target); } });
    }, {threshold: 0.5});
    cards.forEach(function (card) { observer.observe(card); });
  } else { cards.forEach(send); }
}());
