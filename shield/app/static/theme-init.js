// Same convention as /assets/theme-init.js on the public site: the theme is set on <html> before first paint.
(function(){try{var t=localStorage.getItem('vfe-theme');if(!t&&window.matchMedia&&matchMedia('(prefers-color-scheme: dark)').matches)t='dark';if(t==='dark')document.documentElement.setAttribute('data-theme','dark');}catch(e){}})();
