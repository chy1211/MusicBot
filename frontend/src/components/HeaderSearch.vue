<script setup lang="ts">
import {computed, ref, watch, nextTick} from 'vue'
import PlaylistPreviewModal from './PlaylistPreviewModal.vue'
import {headerRequests as requests, resolveHeaderQuery as resolveQuery, confirmHeaderPreview as confirmPreview, clearHeaderPreview as clearPreview, type Preview} from '../composables/useRequests'
import {dashboard, usable} from '../store'
import {t} from '../composables/useLocale'
import {duration, safeURL} from '../composables/useTrack'
const playlist=ref<Preview|null>(null)
const open=ref(false)
const input=ref<HTMLInputElement|null>(null)
const keyword=ref('')
const isPlaylistInput=computed(()=>/([?&]list=|\/playlist\/|\/album\/|music\.youtube\.com\/playlist)/i.test(keyword.value.trim()))
let submitted=''
function clearKeyword(){keyword.value='';change();void nextTick(()=>input.value?.focus())}
watch(()=>dashboard.epoch,()=>{open.value=false;keyword.value='';submitted='';playlist.value=null})
function change(){open.value=false;submitted='';clearPreview()}
function restore(){if(keyword.value.trim()===submitted && submitted && requests.results.length && !requests.loading)open.value=true}
async function search(){
 if(!keyword.value.trim()||!usable.value||requests.loading)return
 requests.query=keyword.value.trim();submitted=requests.query
 await resolveQuery()
 if(requests.query===submitted && requests.results.length)open.value=true
}
async function add(song:Preview){
 if(song.kind==='playlist'){
  playlist.value=song
  open.value=false
  return
 }
 await confirmPreview(song)
 if(!requests.results.length){open.value=false;keyword.value='';submitted=''}
}
function dismissPlaylist(){playlist.value=null;void nextTick(()=>input.value?.focus())}
function finishPlaylist(){if(!requests.results.length){playlist.value=null;keyword.value='';submitted='';open.value=false}}
function key(event:KeyboardEvent){
 if(event.key==='Escape'){open.value=false;return}
 if((event.ctrlKey||event.metaKey)&&event.key.toLowerCase()==='k'){
  event.preventDefault();input.value?.focus()
 }
}
function outside(event:PointerEvent){
 if(!(event.target instanceof Node) || !input.value?.closest('.header-search')?.contains(event.target))open.value=false
}
import {onMounted,onBeforeUnmount} from 'vue'
onMounted(()=>{document.addEventListener('keydown',key);document.addEventListener('pointerdown',outside)})
onBeforeUnmount(()=>{document.removeEventListener('keydown',key);document.removeEventListener('pointerdown',outside)})
function versionLabel(value?:string):string {
 switch(value){
  case 'official_audio':return t('search.version.official_audio')
  case 'mv':return t('search.version.mv')
  case 'live':return t('search.version.live')
  case 'cover':return t('search.version.cover')
  case 'remix':return t('search.version.remix')
  case 'topic':return t('search.version.topic')
  default:return ''
 }
}
</script>
<template><div class="header-search">
  <form class="header-search-form" role="search" @submit.prevent="search">
   <label class="sr-only" for="header-query">{{t('m0246')}}</label>
   <input id="header-query" ref="input" v-model="keyword" type="search" maxlength="2000" :placeholder="t('m0247')" @input="change" autocomplete="off" @focus="restore" @click="restore">
   <span v-if="keyword.trim()" class="search-mode-badge" :class="{'is-playlist':isPlaylistInput}">{{t(isPlaylistInput?'search.modePlaylist':'search.modeTrack')}}</span>
   <button v-if="keyword" id="header-query-clear" type="button" class="search-clear-btn subtle" :aria-label="t('search.clear')" @click="clearKeyword">×</button>
   <button class="primary" type="submit" :disabled="!usable||!keyword.trim()||requests.loading" :aria-busy="requests.loading">{{t(requests.loading?'resolve.resolving':'m0248')}}</button>
  </form>
  <Transition name="glass-pop"><div v-if="open&&requests.results.length" class="header-search-popover" role="region" :aria-label="t('m0252')">
   <div class="header-search-title"><strong>{{t('m0252')}}</strong><button type="button" class="subtle" :aria-label="t('m0253')" @click="open=false">×</button></div>
   <ul><li v-for="song in requests.results" :key="song.preview_id" class="header-result">
    <img v-if="safeURL(song.thumbnail)" :src="safeURL(song.thumbnail)" alt="" loading="lazy" referrerpolicy="no-referrer">
    <div class="header-result-copy"><strong>{{song.title}}</strong><small v-if="song.artist">{{song.artist}}</small><small v-if="song.source">{{song.source}}</small><small v-if="versionLabel(song.version)">{{t('search.titleTagged')}}{{versionLabel(song.version)}}</small><small>{{song.duration?duration(song.duration):t('m0085')}}</small><small v-if="song.reason">{{song.reason}}</small></div>
    <button type="button" :disabled="!usable||!song.allowed||song.pending||dashboard.busy" :aria-label="song.kind==='playlist'?t('m0252'):t('m0612')+' '+song.title" :aria-busy="song.pending" @click="add(song)">{{song.kind==='playlist'?t('m0252'):'＋'}}</button>
   </li></ul>
  </div></Transition>
  <p v-if="requests.error" class="reason" role="alert">{{requests.error}}</p>
  <PlaylistPreviewModal v-if="playlist" :song="playlist" @close="dismissPlaylist" @done="finishPlaylist" @imported="dismissPlaylist"/>
 </div></template>
