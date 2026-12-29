import { apiRequest } from './client'

export interface RemarksTemplate {
  id: number
  name: string
  body: string
  enabled: boolean
  is_default: boolean
  updated_at: string
}

export type RemarksTemplateFields = Pick<
  RemarksTemplate,
  'name' | 'body' | 'enabled' | 'is_default'
>

const endpoint = '/catalog/remarks-templates'

export function getRemarksTemplates(
  manage = false
): Promise<RemarksTemplate[]> {
  return apiRequest(manage ? endpoint + '?manage=1' : endpoint)
}

export function createRemarksTemplate(
  fields: RemarksTemplateFields
): Promise<RemarksTemplate> {
  return apiRequest(endpoint, {
    method: 'POST',
    body: JSON.stringify(fields)
  })
}

export function updateRemarksTemplate(
  id: number,
  fields: Partial<RemarksTemplateFields>
): Promise<RemarksTemplate> {
  return apiRequest(endpoint + '/' + id, {
    method: 'PATCH',
    body: JSON.stringify(fields)
  })
}
