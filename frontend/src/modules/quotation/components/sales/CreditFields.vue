<script setup lang="ts">
import { useI18n } from 'vue-i18n'
import { sections } from './creditFields'
defineProps<{ group: number; disabled: boolean }>()
const fields = defineModel<Record<string, string>>({ required: true })
const { locale } = useI18n()
const t = (en: string, cn: string) => (locale.value.startsWith('zh') ? cn : en)
</script>
<template>
  <section class="dm-card p-4 space-y-3">
    <h2 class="font-semibold">
      {{ group === 2 ? 6 : group + 2 }}.
      {{ t(sections[group][0], sections[group][1]) }}
    </h2>
    <div class="grid gap-3 sm:grid-cols-2">
      <label
        v-for="field in sections[group][2]"
        :key="field[0]"
        :class="[
          'min-w-0 text-xs text-dm-text-secondary',
          { 'sm:col-span-2': field.length === 4 }
        ]"
      >
        {{ t(field[1], field[2]) }}
        <textarea
          v-if="/address|remarks|instruction/.test(field[0])"
          rows="2"
          v-model="fields[field[0]]"
          maxlength="4000"
          :disabled="disabled"
          :name="field[0]"
          class="dm-input mt-1 w-full !h-auto"
        />
        <input
          v-else
          v-model="fields[field[0]]"
          maxlength="4000"
          :disabled="disabled"
          :name="field[0]"
          class="dm-input mt-1 w-full"
        />
      </label>
    </div>
  </section>
</template>
