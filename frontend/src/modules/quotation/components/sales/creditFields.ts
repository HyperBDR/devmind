import type { CreditLine, CreditSource } from '../../api/credits'
import { decimal, scaled } from '../../utils/creditMath'

export const sections = [
  [
    'Issuer',
    '开具方信息',
    [
      ['seller_name', 'Company', '公司名称', true],
      ['seller_address', 'Address', '公司地址', true],
      ['seller_website', 'Website', '网址'],
      ['seller_email', 'Email', '邮箱'],
      ['seller_tax_id', 'Tax ID', '税务登记号']
    ]
  ],
  [
    'Bill to',
    '客户信息',
    [
      ['customer_name', 'Company', '客户名称', true],
      ['customer_contact_person', 'Name', '客户联系人'],
      ['customer_contact_phone', 'Contact #', '联系电话'],
      ['customer_address', 'Address', '客户地址', true],
      ['customer_contact_email', 'Email', '客户邮箱'],
      ['customer_tax_id', 'Tax ID', '客户税号'],
      ['contact_person', 'Contact person', '业务联系人'],
      ['contact_email', 'Contact email', '业务邮箱'],
      ['contract_number', 'Contract number', '合同编号'],
      ['purchase_order_no', 'PO number', '采购订单号']
    ]
  ],
  [
    'Remarks & bank details',
    '备注及银行信息',
    [
      ['remarks', 'Remarks', '备注', true],
      ['bank_account_name', 'Account name', '账户名称'],
      ['bank_name', 'Bank name', '开户银行'],
      ['bank_address', 'Bank address', '银行地址', true],
      ['bank_account_number', 'Account number', '银行账号'],
      ['bank_code', 'Bank code', '银行代码'],
      ['bank_branch_code', 'Branch code', '分行代码'],
      ['bank_swift_code', 'SWIFT code', 'SWIFT 代码'],
      ['remittance_instruction', 'Remittance instructions', '汇款说明', true]
    ]
  ]
] as const

export function defaults(source: CreditSource): Record<string, string> {
  const data: Record<string, string> = {}
  for (const group of sections)
    for (const [key] of group[2]) data[key] = source[key] ?? ''
  return data
}

export function extended(item: CreditLine) {
  const qty = scaled(item.quantity, 4)
  const price = scaled(item.unit_price, 4)
  if (!qty || price === null) return ''
  return decimal((qty * price + 500000n) / 1000000n)
}
