const paymentAmount = document.querySelector('.topups input[name="amount"]');
if (paymentAmount) {
  const preview = paymentAmount.form.querySelector('output');
  const updateCoins = () => {
    const n = paymentAmount.valueAsNumber / 10;
    preview.textContent = !paymentAmount.value ? '' : paymentAmount.validity.valid
      ? `${n} Vibe coin${n === 1 ? '' : 's'} after approval`
      : 'Enter a multiple of N$10.';
  };
  paymentAmount.addEventListener('input', updateCoins);
  updateCoins();
}
