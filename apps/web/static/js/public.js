(() => {
  const menu = document.querySelector('[data-public-menu]');
  const nav = document.querySelector('.public-nav nav');
  if (menu && nav) {
    menu.addEventListener('click', () => {
      const open = nav.dataset.open === '1';
      nav.dataset.open = open ? '0' : '1';
      nav.style.display = open ? '' : 'flex';
      nav.style.position = open ? '' : 'absolute';
      nav.style.top = open ? '' : '62px';
      nav.style.right = open ? '' : '14px';
      nav.style.left = open ? '' : '14px';
      nav.style.padding = open ? '' : '14px';
      nav.style.background = open ? '' : '#fff';
      nav.style.border = open ? '' : '1px solid #e7edf5';
      nav.style.borderRadius = open ? '' : '14px';
      nav.style.boxShadow = open ? '' : '0 18px 40px #16366a22';
      nav.style.flexDirection = open ? '' : 'column';
    });
  }
})();
