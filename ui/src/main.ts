import { createApp } from 'vue'
import './themes'
import './styles/main.css'
import App from './App.vue'
import { createAppRouter } from './router'
import { isEmbedded, watchEmbedOnScreen } from './utils/embed'

if (isEmbedded()) watchEmbedOnScreen()
createApp(App).use(createAppRouter()).mount('#app')
