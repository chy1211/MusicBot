<script setup lang="ts">
import {defineAsyncComponent,onMounted,onBeforeUnmount,ref,watch,nextTick} from 'vue'
import {useRoute,useRouter} from 'vue-router'
import {dashboard} from '../store'
import {t} from '../composables/useLocale'
import {APP_VERSION} from '../version'
import {useLibrary} from '../composables/useLibrary'
import Sidebar from '../components/Sidebar.vue'
import PageHeader from '../components/PageHeader.vue'
const PlayView=defineAsyncComponent(()=>import('./PlayView.vue'))
import MobileLandscapePlayer from '../components/MobileLandscapePlayer.vue'
const PopularView=defineAsyncComponent(()=>import('./PopularView.vue'))
const LibraryView=defineAsyncComponent(()=>import('./LibraryView.vue'))
const AdminView=defineAsyncComponent(()=>import('./AdminView.vue'))
import Dialogs from '../components/Dialogs.vue'
import LyricsPanel from '../components/LyricsPanel.vue'
import PlaybackBar from '../components/PlaybackBar.vue'
const route=useRoute(),router=useRouter()
const library=useLibrary()
const mobileHeaderHidden=ref(false)
let lastScrollY=0
let scrollDelta=0
function navigate(event:Event){const page=(event as CustomEvent<string>).detail;if(['play','library','popular','admin'].includes(page))void router.push('/'+page)}
function handleScroll(){
  if(window.innerWidth>760){mobileHeaderHidden.value=false;lastScrollY=window.scrollY;scrollDelta=0;return}
  const active=document.activeElement
  if(active&&(active.id==='header-query'||active.closest?.('.header-search,.account-actions,.palette-picker'))){mobileHeaderHidden.value=false;lastScrollY=window.scrollY;scrollDelta=0;return}
  const y=window.scrollY
  if(y<=48){mobileHeaderHidden.value=false;lastScrollY=Math.max(0,y);scrollDelta=0;return}
  const maxY=Math.max(0,document.documentElement.scrollHeight-window.innerHeight)
  if(maxY>0&&y>=maxY-24){lastScrollY=y;scrollDelta=0;return}
  const step=y-lastScrollY
  if(step===0)return
  scrollDelta=(Math.sign(step)===Math.sign(scrollDelta))?scrollDelta+step:step
  if(scrollDelta>16&&y>110){mobileHeaderHidden.value=true;scrollDelta=0}
  else if(scrollDelta<-12){mobileHeaderHidden.value=false;scrollDelta=0}
  lastScrollY=y
}
function handleKey(event:KeyboardEvent){if(event.key==='Escape'&&dashboard.drawerOpen)dashboard.drawerOpen=false}
watch(()=>route.path,async()=>{dashboard.drawerOpen=false;mobileHeaderHidden.value=false;lastScrollY=0;scrollDelta=0;await nextTick();window.scrollTo({top:0,behavior:'instant'});document.querySelector<HTMLElement>('main h2')?.focus({preventScroll:true})})
onMounted(()=>{window.addEventListener('musicbot:navigate',navigate);window.addEventListener('scroll',handleScroll,{passive:true});document.addEventListener('keydown',handleKey)})
onBeforeUnmount(()=>{window.removeEventListener('musicbot:navigate',navigate);window.removeEventListener('scroll',handleScroll);document.removeEventListener('keydown',handleKey)})
</script>
<template><div id="dashboard" :class="{'mobile-header-hidden':mobileHeaderHidden,'drawer-open':dashboard.drawerOpen}" :hidden="!dashboard.authenticated"><a class="skip-link" href="#main-content">{{ t('m0231') }}</a><Transition name="backdrop-fade"><div v-if="dashboard.drawerOpen" class="sidebar-backdrop" aria-hidden="true" @click="dashboard.drawerOpen=false"/></Transition><Sidebar/><main id="main-content" tabindex="-1"><PageHeader/><Transition name="view-fade" mode="out-in"><PlayView v-if="dashboard.authenticated&&['/','/play'].includes(route.path)" key="play"/><PopularView v-else-if="dashboard.authenticated&&route.path==='/popular'" key="popular"/><LibraryView v-else-if="dashboard.authenticated&&route.path==='/library'" key="library"/><AdminView v-else-if="dashboard.authenticated&&route.path==='/admin'" key="admin"/></Transition><LibraryView v-if="dashboard.authenticated&&route.path!=='/library'&&library.saveDialogOpen.value"/><footer id="identity-note"><span class="identity-note-copy">{{ t(dashboard.authMode==='discord'?'m0046':'m0047') }}</span><span id="app-version">{{APP_VERSION}}</span></footer></main><Dialogs/><LyricsPanel/><PlaybackBar/><MobileLandscapePlayer/></div></template>
