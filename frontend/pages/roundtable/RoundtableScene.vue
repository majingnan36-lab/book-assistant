<script setup>
import { computed, ref, watch } from 'vue';

const props = defineProps({
  guests: { type: Array, required: true },
  activity: { type: Object, required: true },
  speaker: Object,
  speeches: { type: Map, required: true },
  failedCovers: { type: Set, required: true },
});
const emit = defineEmits(['cover-error']);
const audience = ref(null);
const cinema = computed(() => props.guests.length > 6);
const visibleSpeaker = computed(() => props.guests.some(({ book }) => book.id === props.speaker?.id) ? props.speaker : null);
const seats = computed(() => props.guests.map((guest, index) => {
  if (cinema.value) return guest;
  // The host occupies the bottom of the ellipse. Space the guests around the remaining arc.
  const angle = Math.PI / 2 + (index + 1) * 2 * Math.PI / (props.guests.length + 1);
  return {
    ...guest,
    position: { '--seat-x': `${50 + Math.cos(angle) * 36}%`, '--seat-y': `${48 + Math.sin(angle) * 34}%` },
  };
}));

watch(visibleSpeaker, speaker => {
  const floor = audience.value;
  if (!cinema.value || !speaker || !floor) return;
  const seat = floor.querySelector(`[data-book="${CSS.escape(speaker.id)}"]`);
  if (seat && (seat.offsetTop < floor.scrollTop || seat.offsetTop + seat.offsetHeight > floor.scrollTop + floor.clientHeight)) {
    floor.scrollTo({ top: Math.max(0, seat.offsetTop - 8),
      behavior: window.matchMedia('(prefers-reduced-motion: reduce)').matches ? 'instant' : 'smooth' });
  }
}, { flush: 'post' });
</script>

<template>
  <section class="roundtable-room" aria-labelledby="room-title">
    <header class="room-heading">
      <h2 id="room-title">{{ cinema ? '书籍影院' : '圆桌席位' }}</h2>
      <span>{{ seats.length ? `${seats.length} 本书已入席` : '等待书籍入席' }}</span>
    </header>
    <div :class="cinema ? 'cinema-scene' : 'room-scene'" :data-seat-count="seats.length">
      <div v-if="cinema" class="cinema-stage">
        <div class="cinema-screen">
          <span v-if="visibleSpeaker">{{ visibleSpeaker.stage === 'reply' ? '刚刚回应' : '刚刚发言' }}</span>
          <strong v-if="visibleSpeaker" :key="visibleSpeaker.sequence" class="cinema-speaker">{{ visibleSpeaker.title }}</strong>
          <strong v-else>圆桌讨论放映厅</strong>
        </div>
        <div class="room-host cinema-host">
          <span class="room-chair" aria-hidden="true"><span class="room-host-avatar"></span></span>
          <span class="room-seat-name">你 · 主持人</span>
        </div>
      </div>
      <template v-else>
        <div class="room-rug" aria-hidden="true"></div>
        <div class="room-plant room-plant-left" aria-hidden="true"><i></i><i></i><i></i><i></i></div>
        <div class="room-plant room-plant-right" aria-hidden="true"><i></i><i></i><i></i><i></i></div>
        <div class="room-table" aria-hidden="true">
          <div class="room-notebook"><i></i><i></i></div>
          <div class="room-pencil"></div>
          <div class="room-tea"></div>
        </div>
        <div class="room-seat room-host">
          <span class="room-chair" aria-hidden="true"><span class="room-host-avatar"></span></span>
          <span class="room-seat-name">你 · 主持人</span>
        </div>
      </template>
      <div ref="audience" :class="cinema ? 'cinema-audience' : 'room-audience'" :tabindex="cinema ? 0 : undefined"
        :role="cinema ? 'region' : undefined" :aria-label="cinema ? '台下座席' : undefined">
        <TransitionGroup :key="cinema" name="seat" tag="ul" :class="cinema ? 'cinema-seats' : 'room-seats'"
          aria-label="参与讨论的书籍" role="list">
          <li v-for="{ book, tone, position } in seats" :key="book.id" class="room-seat" :data-book="book.id"
            :data-tone="tone" :data-activity="activity[book.id]?.state"
            :data-spotlight="visibleSpeaker?.id === book.id ? '' : undefined" :style="position">
            <span class="room-chair" aria-hidden="true">
              <span class="agent-cover">
                <img v-if="book.cover_url && !failedCovers.has(book.id)" :src="book.cover_url" alt=""
                  @error="emit('cover-error', book.id)">
              </span>
            </span>
            <span class="room-seat-name" :title="book.title"><span>{{ book.title }}</span></span>
            <span v-if="activity[book.id]" class="room-seat-status">{{ activity[book.id].label }}</span>
            <span v-if="speeches.has(book.id)" :key="speeches.get(book.id)" class="seat-speech-burst" aria-hidden="true"><i></i><i></i><i></i></span>
          </li>
        </TransitionGroup>
      </div>
    </div>
  </section>
</template>
