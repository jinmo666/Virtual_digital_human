import { createApp } from 'vue';
import App from './App.vue';
import './styles/global.css';

// Conditionally enhance <input type="checkbox" switch> when native support is absent
if (typeof HTMLInputElement !== 'undefined' && !('switch' in HTMLInputElement.prototype)) {
  import('input-switch-polyfill');
}

createApp(App).mount('#app');
