/* Math rendering is local; no PDF content is sent to a provider. */
document.addEventListener('DOMContentLoaded', () => {
  if (typeof renderMathInElement === 'function') {
    renderMathInElement(document.body, {delimiters: [
      {left: '$$', right: '$$', display: true}, {left: '$', right: '$', display: false},
      {left: '\\(', right: '\\)', display: false}, {left: '\\[', right: '\\]', display: true}
    ], throwOnError: false});
  }
});
