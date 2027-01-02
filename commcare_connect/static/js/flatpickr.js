import flatpickr from 'flatpickr';
import monthSelectPlugin from 'flatpickr/dist/esm/plugins/monthSelect';
import 'flatpickr/dist/flatpickr.css';
import 'flatpickr/dist/plugins/monthSelect/style.css';

// flatpickr makes its input readonly so the value can only be picked, not typed. The class tells
// tailwind.css not to grey out that input like a locked readonly field.
const PICKER_INPUT_CLASS = 'picker-input';

window.monthPickr = (
  selector,
  flatPickrConfig = {},
  monthPluginConfig = {},
) => {
  const pickers = flatpickr(selector, {
    plugins: [new monthSelectPlugin({ ...monthPluginConfig })],
    ...flatPickrConfig,
  });
  // flatpickr resolves the selector, so this takes whatever it takes (a selector, an element or a list
  // of them). It returns one instance, or an array when the selector matches several inputs or none.
  // With altInput the user clicks altInput, otherwise the input itself.
  [pickers]
    .flat()
    .forEach((picker) =>
      (picker.altInput || picker.input).classList.add(PICKER_INPUT_CLASS),
    );
  return pickers;
};
