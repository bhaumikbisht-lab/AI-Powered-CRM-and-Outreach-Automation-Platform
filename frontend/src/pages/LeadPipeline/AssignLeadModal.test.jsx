// @vitest-environment jsdom
import React from 'react'
import { describe, it, expect, vi, afterEach, beforeEach } from 'vitest'
import { render, screen, fireEvent, waitFor, cleanup } from '@testing-library/react'
import { LeadTable } from './LeadTable'
import { listLeads, searchTeamMembers, assignLead } from '../../api/leads'

vi.mock('../../api/leads', async (importOriginal) => {
  const actual = await importOriginal()
  return {
    ...actual,
    listLeads: vi.fn(),
    searchTeamMembers: vi.fn(),
    assignLead: vi.fn(),
  }
})

const LEADS = [
  {
    id: 'lead-1',
    organization_name: 'Acme Robotics',
    title: 'Frontend Engineer',
    location: 'Bengaluru',
    source_name: 'LinkedIn',
    experience_min: 0,
    experience_max: 1,
    score: 92,
    score_band: 'high',
    status: 'verified',
    assigned_to: null,
    discovered_at: '2026-10-15T10:00:00Z',
  },
]

const MEMBERS = [
  { id: 'u-2', name: 'Riya Researcher', email: 'researcher@example.com', role: 'researcher', is_active: true },
  { id: 'u-3', name: 'Carl Campaign', email: 'campaign@example.com', role: 'campaign_manager', is_active: true },
]

function mockLeadsPage() {
  listLeads.mockResolvedValue({
    items: LEADS.map((lead) => ({ ...lead })),
    total: 1,
    page: 1,
    page_size: 25,
    total_pages: 1,
  })
}

beforeEach(() => {
  localStorage.clear()
  mockLeadsPage()
  // Mirror the server-side ?search= filtering.
  searchTeamMembers.mockImplementation(async (query = '') =>
    MEMBERS.filter((member) => member.name.toLowerCase().includes(query.toLowerCase()))
  )
  assignLead.mockResolvedValue({ id: 'lead-1', assigned_to: 'u-2' })
})

afterEach(() => {
  cleanup()
  vi.clearAllMocks()
})

describe('FE-37 lead assignment', () => {
  it('never shows the Assign button to non-admin users', async () => {
    render(<LeadTable onSelect={vi.fn()} currentUserRole="researcher" />)

    expect(await screen.findByText('Acme Robotics')).toBeTruthy()
    expect(screen.queryByRole('button', { name: /^assign /i })).toBeNull()
  })

  it('does not flash Assign while the role is still loading', async () => {
    localStorage.setItem('auth_user', JSON.stringify({ id: 'u-1', role: 'admin' }))
    render(<LeadTable onSelect={vi.fn()} currentUserRole={null} />)

    expect(await screen.findByText('Acme Robotics')).toBeTruthy()
    expect(screen.queryByRole('button', { name: /^assign /i })).toBeNull()
  })

  it('shows Assign to admins, filters members by name, and updates the row on confirm', async () => {
    render(<LeadTable onSelect={vi.fn()} currentUserRole="admin" />)

    fireEvent.click(await screen.findByRole('button', { name: /assign frontend engineer/i }))

    // Confirm stays disabled until a team member is selected.
    const confirm = await screen.findByRole('button', { name: 'Assign Lead' })
    expect(confirm.disabled).toBe(true)

    // Both active members load, then searching by name filters the dropdown.
    expect(await screen.findByRole('option', { name: /riya researcher/i })).toBeTruthy()
    expect(screen.getByRole('option', { name: /carl campaign/i })).toBeTruthy()

    fireEvent.change(screen.getByLabelText(/search team members/i), {
      target: { value: 'riya' },
    })

    await waitFor(() => {
      expect(searchTeamMembers).toHaveBeenCalledWith('riya')
      expect(screen.queryByRole('option', { name: /carl campaign/i })).toBeNull()
    })

    fireEvent.click(screen.getByRole('option', { name: /riya researcher/i }))
    expect(confirm.disabled).toBe(false)

    fireEvent.click(confirm)

    await waitFor(() => {
      expect(assignLead).toHaveBeenCalledWith('lead-1', 'u-2')
    })

    // Modal closes and the row shows the new assignee without a reload.
    await waitFor(() => {
      expect(screen.queryByRole('dialog')).toBeNull()
    })
    expect(screen.getByText('Riya Researcher')).toBeTruthy()
    expect(screen.queryByText('Unassigned')).toBeNull()
  })

  it('shows an empty state when no team member matches the search', async () => {
    render(<LeadTable onSelect={vi.fn()} currentUserRole="admin" />)

    fireEvent.click(await screen.findByRole('button', { name: /assign frontend engineer/i }))
    expect(await screen.findByRole('option', { name: /riya researcher/i })).toBeTruthy()

    fireEvent.change(screen.getByLabelText(/search team members/i), {
      target: { value: 'nobody' },
    })

    expect(await screen.findByText(/no active team members match/i)).toBeTruthy()
    expect(screen.getByRole('button', { name: 'Assign Lead' }).disabled).toBe(true)
  })

  it('keeps the modal open and shows the error when assigning fails', async () => {
    assignLead.mockRejectedValueOnce(new Error('Lead has already been claimed'))
    render(<LeadTable onSelect={vi.fn()} currentUserRole="admin" />)

    fireEvent.click(await screen.findByRole('button', { name: /assign frontend engineer/i }))
    fireEvent.click(await screen.findByRole('option', { name: /carl campaign/i }))
    fireEvent.click(screen.getByRole('button', { name: 'Assign Lead' }))

    expect(await screen.findByText('Lead has already been claimed')).toBeTruthy()
    expect(screen.getByRole('dialog')).toBeTruthy()
    expect(screen.getByText('Unassigned')).toBeTruthy()
  })
})
