/* Local browser preview only. It supplies the Bale SDK surface without changing server auth. */
(() => {
  globalThis.Bale = {
    WebApp: {
      initData: '',
      ready() {},
      expand() {},
    },
  };
})();
