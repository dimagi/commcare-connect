import TagInput from './tag_input';

// Must match weighted_overall_score, which computes the saved score on the server.
window.reviewScore = () => ({
  score: 0,
  init() {
    this.update();
  },
  update() {
    let total = 0;
    this.$root.querySelectorAll('[data-weight]').forEach((criterion) => {
      const picked = criterion.querySelector('input[type="radio"]:checked');
      if (picked) {
        total += (Number(picked.value) * Number(criterion.dataset.weight)) / 10;
      }
    });
    this.score = Math.round(total);
  },
});

document.addEventListener('DOMContentLoaded', () => {
  document
    .querySelectorAll('textarea[name="tags"]')
    .forEach((textarea) =>
      TagInput.attach(textarea, { separators: [',', 'Enter'] }),
    );
});
