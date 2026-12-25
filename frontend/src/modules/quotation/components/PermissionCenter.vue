<script setup>
import { ref } from 'vue'
import { useQuotationI18n } from '../composables/useQuotationI18n'
import DeskMembers from './DeskMembers.vue'
import ViewPermissionPage from './ViewPermissionPage.vue'

const { t } = useQuotationI18n()
const advancedOpen = ref(false)
</script>

<template>
  <section class="space-y-5">
    <DeskMembers />
    <details class="dm-card p-4" @toggle="advancedOpen = $event.target.open">
      <summary class="cursor-pointer font-medium">
        {{ t('quotation.permissionCenter.existingAccessManagement') }}
      </summary>
      <ViewPermissionPage v-if="advancedOpen" class="mt-4" />
    </details>
  </section>
</template>
