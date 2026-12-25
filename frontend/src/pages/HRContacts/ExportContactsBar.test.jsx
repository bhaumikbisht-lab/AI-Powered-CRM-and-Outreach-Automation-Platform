// @vitest-environment jsdom
import React from 'react'
import { describe, it, expect, vi, afterEach } from 'vitest'
import { render, screen, fireEvent, waitFor, cleanup } from '@testing-library/react'
import ExportContactsBar from './ExportContactsBar'

const contacts = [
  { name: 'Asha Rao', role_title: 'HR Manager', company: 'Acme, Inc', email: 'asha@acme.com', verification_status: 'valid', phone: '+91 98765 43210', linkedin_url: 'https://linkedin.com/in/asha' },
  { name: 'Ben "BJ" Lee', role_title: 'Recruiter', company: 'Globex', email: 'ben@globex.com', verification_status: 'risky', phone: '', linkedin_url: '' },
  { name: '=cmd', role_title: 'Talent Lead', company: 'Initech', email: 'ASHA@acme.com', verification_status: 'valid', phone: '', linkedin_url: '' },
]

afterEach(cleanup)

describe('ExportContactsBar', () => {
  it('copies only unique verified emails, comma-separated, and shows a toast', async () => {
    const writeText = vi.fn().mockResolvedValue()
    Object.assign(navigator, { clipboard: { writeText } })
    render(<ExportContactsBar contacts={contacts} />)
    fireEvent.click(screen.getByText('Copy Verified Emails'))
    await waitFor(() => expect(writeText).toHaveBeenCalledWith('asha@acme.com'))
    expect((await screen.findByRole('status')).textContent).toBe('Copied 1 verified emails.')
  })

  it('exports a CSV with the required columns and safe quoting', async () => {
    let captured
    globalThis.URL.createObjectURL = vi.fn((blob) => {
      captured = blob
      return 'blob:test'
    })
    globalThis.URL.revokeObjectURL = vi.fn()
    render(<ExportContactsBar contacts={contacts} />)
    fireEvent.click(screen.getByText('Export CSV'))
    const text = await new Promise((resolve) => {
      const reader = new FileReader()
      reader.onload = () => resolve(String(reader.result).replace('\uFEFF', ''))
      reader.readAsText(captured)
    })
    const lines = text.split('\r\n')
    expect(lines[0]).toBe('"Name","Role","Company","Email","Verification Status","Phone","LinkedIn URL"')
    expect(lines[1]).toContain('"Acme, Inc"')
    expect(lines[1]).toContain('"+91 98765 43210"')
    expect(lines[2]).toContain('"Ben ""BJ"" Lee"')
    expect(lines[3]).toContain('"\'=cmd"')
    expect((await screen.findByRole('status')).textContent).toBe('Exported 3 contacts to CSV.')
  })

  it('disables both buttons when there are no contacts', () => {
    render(<ExportContactsBar contacts={[]} />)
    expect(screen.getByText('Export CSV').closest('button').disabled).toBe(true)
    expect(screen.getByText('Copy Verified Emails').closest('button').disabled).toBe(true)
  })
})