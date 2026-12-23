<script setup>
import { onBeforeUnmount, onMounted, ref, watch } from 'vue';
import { activeTheme } from '../../shared/reading-preferences.js';

const props = defineProps({ trend: { type: Array, required: true }, lines: { type: Array, required: true },
  max: Number, unit: String, selected: Number });
const emit = defineEmits(['select']);
const canvas = ref(null);
const left = 49;
const pad = 26;
const formatter = new Intl.NumberFormat('zh-CN', { notation: 'compact', maximumFractionDigits: 1 });
let observer;

function draw() {
  const element = canvas.value;
  if (!element?.clientWidth || !props.trend.length) return;
  const width = element.clientWidth;
  const height = element.clientHeight;
  const ratio = window.devicePixelRatio || 1;
  element.width = Math.round(width * ratio);
  element.height = Math.round(height * ratio);
  const ctx = element.getContext('2d');
  const palette = getComputedStyle(element);
  const color = name => palette.getPropertyValue(name).trim();
  ctx.scale(ratio, ratio);
  const top = 18;
  const bottom = height - 31;
  const right = width - pad;
  const count = props.trend.length;
  const series = props.lines.map(line => ({
    color: color(line.color),
    points: props.trend.map(bucket => bucket[line.key] ?? 0),
  }));
  const max = props.max || Math.max(1, ...series.flatMap(line => line.points));
  const x = i => left + (right - left) * i / Math.max(1, count - 1);
  const y = value => bottom - (bottom - top) * value / max;
  ctx.font = '11px system-ui';
  ctx.fillStyle = color('--chart-text');
  ctx.textBaseline = 'middle';
  ctx.textAlign = 'right';
  for (let tick = 0; tick <= 4; tick++) {
    const value = max * tick / 4;
    ctx.strokeStyle = color('--chart-grid');
    ctx.setLineDash(tick ? [3, 5] : []);
    ctx.beginPath();
    ctx.moveTo(left, y(value));
    ctx.lineTo(right, y(value));
    ctx.stroke();
    ctx.fillText(formatter.format(value) + (props.unit === '%' ? '%' : ''), left - 7, y(value));
  }
  ctx.setLineDash([]);
  ctx.textAlign = 'center';
  const ticks = Math.min(count, width < 410 ? 4 : 7);
  for (let tick = 0; tick < ticks; tick++) {
    const index = Math.round((count - 1) * tick / Math.max(1, ticks - 1));
    ctx.fillText(props.trend[index].label, x(index), height - 15);
  }
  if (props.selected != null) {
    ctx.fillStyle = color('--chart-focus');
    const step = Math.min(22, (right - left) / count);
    ctx.fillRect(x(props.selected) - step / 2, top, step, bottom - top);
  }
  ctx.lineWidth = 2.5;
  ctx.lineCap = 'round';
  ctx.lineJoin = 'round';
  for (const { color: stroke, points } of series) {
    ctx.strokeStyle = ctx.fillStyle = stroke;
    ctx.beginPath();
    points.forEach((value, i) => {
      if (i === 0) ctx.moveTo(x(i), y(value));
      else ctx.lineTo(x(i), y(value));
    });
    ctx.stroke();
    points.forEach((value, i) => {
      ctx.beginPath();
      ctx.arc(x(i), y(value), i === props.selected ? 4.5 : 2.5, 0, Math.PI * 2);
      ctx.fill();
    });
  }
}

function point(event) {
  const fraction = (event.offsetX - left) / Math.max(1, canvas.value.clientWidth - left - pad);
  const last = props.trend.length - 1;
  emit('select', Math.max(0, Math.min(last, Math.round(fraction * last))));
}

function move(event) {
  if (!['ArrowLeft', 'ArrowRight'].includes(event.key)) return;
  event.preventDefault();
  const next = (props.selected ?? 0) + (event.key === 'ArrowRight' ? 1 : -1);
  emit('select', Math.max(0, Math.min(props.trend.length - 1, next)));
}

onMounted(() => {
  observer = new ResizeObserver(draw);
  observer.observe(canvas.value);
});
watch(() => [props.trend, props.lines, props.selected, activeTheme.value], draw, { flush: 'post' });
onBeforeUnmount(() => observer?.disconnect());
</script>

<template>
  <canvas ref="canvas" tabindex="0" aria-label="指标趋势折线图，使用左右方向键查看数据"
    @pointermove="point" @pointerdown="point" @keydown="move"></canvas>
</template>
