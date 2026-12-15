(() => {
  const form = document.querySelector('#payment');
  if (!form) return;
  const {coins, amount, phone, quote} = form.elements;
  const input = coins || amount;
  const summary = form.querySelector('output');
  function update() {
    const n = input.valueAsNumber;
    const valid = input.validity.valid && Number.isInteger(n);
    if (coins) {
      const bank = n > 10;
      document.querySelector('#mobile').hidden = phone.disabled = bank;
      const fields = document.querySelector('#bank');
      fields.hidden = fields.disabled = !bank;
      quote.value = valid ? [bank ? 'bank' : 'ewallet',n,n*9].join(':') : '';
      summary.textContent = valid ? (bank ? 'Bank transfer' : 'eWallet') +
        ' · Gross N$' + n*10 + ' · Fee N$' + n + ' · You receive N$' + n*9 : '';
    } else {
      summary.textContent = valid ? n/10 + ' Vibe coin' + (n===10?'':'s') + ' after approval' : '';
    }
  }
  form.addEventListener('input', e => {
    if (e.target !== input && e.target.name !== 'method') return;
    form.elements.terms.checked = false;
    update();
  });
  update();
})();
