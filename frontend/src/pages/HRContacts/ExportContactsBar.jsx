import React, { useEffect, useState } from 'react'
import { Button } from '../../components/ui/Button'

const COLUMNS = [
  { header: 'Name', key: 'name' },
  { header: 'Role', key: 'role_title' },
  { header: 'Company', key: 'company' },
  { header: 'Email', key: 'email' },
  { header: 'Verification Status', key: 'verification_status' },
  { header: 'Phone', key: 'phone' },
  { header: 'LinkedIn URL', key: 'linkedin_url' },
]

// Quote every cell, double inner quotes, and neutralise spreadsheet formulas (=, +, -, @).
function csvCell(value) {
  let text = value == null ? '' : String(value)
  const looksLikePhone = /^\+?[\d\s()-]+$/.test(text)
  if (!looksLikePhone && /^[=+\-@\t\r]/.test(text)) text = `'${text}`
  return `"${text.replace(/"/g, '""')}"`
}

function buildContactsCsv(contacts) {
  const header = COLUMNS.map((c) => csvCell(c.header)).join(',')
  const rows = contacts.map((contact) =>
    COLUMNS.map((c) => csvCell(contact[c.key])).join(',')
  )
  return [header, ...rows].join('\r\n')
}

 function getVerifiedEmails(contacts) {
  const seen = new Set()
  const emails = []
  for (const contact of contacts) {
    const email = (contact.email || '').trim()
    if (contact.verification_status === 'valid' && email && !seen.has(email.toLowerCase())) {
      seen.add(email.toLowerCase())
      emails.push(email)
    }
  }
  return emails
}

async function copyText(text) {
  if (navigator.clipboard?.writeText) {
    await navigator.clipboard.writeText(text)
    return
  }
  const area = document.createElement('textarea')
  area.value = text
  document.body.appendChild(area)
  area.select()
  const ok = document.execCommand('copy')
  document.body.removeChild(area)
  if (!ok) throw new Error('Copy failed')
}

/**
 * Export toolbar for the HR Contacts page (FE-42).
 * Props:
 *  - contacts: the currently filtered contacts shown in the table
 *  - filename: name of the downloaded CSV file
 */
export default function ExportContactsBar({ contacts = [], filename = 'hr-contacts.csv' }) {
  const [toast, setToast] = useState(null)

  useEffect(() => {
    if (!toast) return undefined
    const timer = setTimeout(() => setToast(null), 3000)
    return () => clearTimeout(timer)
  }, [toast])

  const handleExport = () => {
    // The BOM keeps accented names readable when the file is opened in Excel.
    const blob = new Blob(['\uFEFF' + buildContactsCsv(contacts)], {
      type: 'text/csv;charset=utf-8;',
    })
    const url = URL.createObjectURL(blob)
    const link = document.createElement('a')
    link.href = url
    link.download = filename
    document.body.appendChild(link)
    link.click()
    document.body.removeChild(link)
    URL.revokeObjectURL(url)
    setToast({ type: 'success', message: `Exported ${contacts.length} contacts to CSV.` })
  }

  const handleCopy = async () => {
    const emails = getVerifiedEmails(contacts)
    if (emails.length === 0) {
      setToast({ type: 'error', message: 'No verified emails in the current view.' })
      return
    }
    try {
      await copyText(emails.join(','))
      setToast({ type: 'success', message: `Copied ${emails.length} verified emails.` })
    } catch {
      setToast({ type: 'error', message: 'Could not copy to the clipboard.' })
    }
  }

  const isEmpty = contacts.length === 0

  return (
    <div style={{ display: 'flex', alignItems: 'center', gap: '8px', flexWrap: 'wrap' }}>
      <Button variant="secondary" onClick={handleExport} disabled={isEmpty}>
        Export CSV
      </Button>
      <Button variant="secondary" onClick={handleCopy} disabled={isEmpty}>
        Copy Verified Emails
      </Button>
      {toast && (
        <span
          role="status"
          style={{
            padding: '6px 12px',
            borderRadius: 'var(--radius-md)',
            fontSize: '14px',
            backgroundColor: toast.type === 'success' ? 'var(--color-score-high-bg)' : '#fee2e2',
            color: toast.type === 'success' ? 'var(--color-score-high)' : '#991b1b',
          }}
        >
          {toast.message}
        </span>
      )}
    </div>
  )
}