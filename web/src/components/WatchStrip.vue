<template>
  <div class="watch-strip">
    <div class="ws-scroll">
      <div
        v-for="w in list"
        :key="w.code"
        class="ws-card"
        :class="{ active: selected === w.code }"
        @click="$emit('select', w.code)"
      >
        <div class="ws-name">{{ w.name }}</div>
        <div class="ws-price num" :class="pctCls(w.pct)">{{ w.price ?? "—" }}</div>
        <div class="ws-pct num" :class="pctCls(w.pct)">{{ fmtPct(w.pct) }}</div>
        <div class="ws-pe" v-if="w.pe">PE {{ w.pe.toFixed(1) }}</div>
      </div>
      <div class="ws-card ws-add" @click="$emit('add')">
        <div class="ws-plus">＋</div>
        <div class="ws-add-label">加自选</div>
      </div>
    </div>
  </div>
</template>

<script setup>
import { pctCls, fmtPct } from "../api.js";

defineProps({
  list: { type: Array, default: () => [] },
  selected: String,
});
defineEmits(["select", "add"]);
</script>

<style scoped>
.watch-strip{margin-bottom:var(--sp-4)}
.ws-scroll{
  display:flex;gap:var(--sp-2);overflow-x:auto;padding:2px;
  scrollbar-width:none;
}
.ws-scroll::-webkit-scrollbar{display:none}
.ws-card{
  flex-shrink:0;width:108px;
  background:var(--bg-surface);
  border:1px solid var(--border-color);
  border-radius:var(--r-card);
  padding:10px 12px;
  box-shadow:var(--shadow-card);
  transition:transform .18s var(--ease-out),
    border-color .18s var(--ease-out),
    background-color .18s var(--ease-out),
    box-shadow .18s var(--ease-out);
}
.ws-card:hover{
  border-color:var(--border-hover);
  box-shadow:var(--shadow-hover);
  transform:translateY(-1px);
}
.ws-card:active{transform:scale(.96)}
.ws-card.active{
  border-color:var(--accent-border);
  background:var(--accent-dim);
  box-shadow:var(--shadow-hover);
}
.ws-name{
  font-size:var(--fs-sm);font-weight:600;color:var(--text-primary);
  white-space:nowrap;overflow:hidden;text-overflow:ellipsis;margin-bottom:5px;
}
.ws-price{font-size:var(--fs-lg);font-weight:600;color:var(--text-primary)}
.ws-pct{font-size:var(--fs-xs);margin-top:1px}
.ws-pe{font-size:10px;color:var(--text-secondary);margin-top:4px}
.ws-add{
  display:flex;flex-direction:column;align-items:center;justify-content:center;
  color:var(--text-secondary);border-style:dashed;
  background:var(--bg-subtle);
}
.ws-add:hover{
  border-color:var(--accent-border);
  background:var(--accent-dim);
}
.ws-plus{font-size:20px;color:var(--accent);transition:transform .18s var(--ease-out)}
.ws-add:hover .ws-plus{transform:scale(1.08)}
.ws-add-label{font-size:var(--fs-xs);margin-top:4px}
</style>
