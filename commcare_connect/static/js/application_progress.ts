// Tracks the application form's answered questions as the applicant fills them in, for its progress strip.
// Each question is an element with data-question (and data-required when it must be answered); one with
// data-saved-file already has an uploaded answer.

interface ApplicationProgress {
  answered: number;
  total: number;
  requiredLeft: number;
  readonly percent: number;
  init(): void;
  update(): void;
}

// What Alpine adds to `this` in a component's methods.
interface AlpineMagics {
  $root: HTMLElement;
}

type AnswerField = HTMLInputElement | HTMLTextAreaElement | HTMLSelectElement;

declare global {
  interface Window {
    applicationProgress: typeof applicationProgress;
  }
}

function applicationProgress(): ApplicationProgress &
  ThisType<ApplicationProgress & AlpineMagics> {
  return {
    answered: 0,
    total: 0,
    requiredLeft: 0,
    init() {
      this.update();
      this.$root.addEventListener('input', () => this.update());
      this.$root.addEventListener('change', () => this.update());
    },
    update() {
      const questions = [...this.$root.querySelectorAll('[data-question]')];
      let answered = 0;
      let requiredLeft = 0;
      for (const question of questions) {
        if (isAnswered(question)) {
          answered += 1;
        } else if (question.hasAttribute('data-required')) {
          requiredLeft += 1;
        }
      }
      this.total = questions.length;
      this.answered = answered;
      this.requiredLeft = requiredLeft;
    },
    get percent() {
      return this.total ? Math.round((this.answered / this.total) * 100) : 0;
    },
  };
}

function isAnswered(question: Element): boolean {
  if (question.hasAttribute('data-saved-file')) {
    return true;
  }
  return [
    ...question.querySelectorAll<AnswerField>('input, textarea, select'),
  ].some((field) => field.type !== 'hidden' && hasValue(field));
}

function hasValue(field: AnswerField): boolean {
  if (field instanceof HTMLInputElement) {
    switch (field.type) {
      case 'file':
        return (field.files?.length ?? 0) > 0;
      // Each option has a value whether or not it is picked.
      case 'radio':
      case 'checkbox':
        return field.checked;
    }
  }
  return field.value.trim() !== '';
}

window.applicationProgress = applicationProgress;

// A module, so the Window declaration above can extend the global type.
export {};
