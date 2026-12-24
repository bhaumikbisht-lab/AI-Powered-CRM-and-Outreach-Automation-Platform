import React, { useCallback, useEffect, useRef, useState } from 'react'
import { Modal } from '../../components/ui/Modal'
import { Button } from '../../components/ui/Button'
import { Input } from '../../components/ui/Input'
import { Spinner } from '../../components/feedback/Spinner'
import { assignLead, searchTeamMembers } from '../../api/leads'

/**
 * AssignLeadModal (FE-37)
 *
 * Admin-only lead assignment: search active team members
 * (GET /users?search=...), pick one, and confirm to assign the lead
 * (POST /leads/{id}/assign). The assigned lead then belongs to that
 * member's My Leads workspace.
 *
 * Props:
 *  - lead               Lead being assigned ({ id, organization_name, title }).
 *  - isOpen             Whether the modal is shown.
 *  - onClose()          Called on cancel / Escape / backdrop click / success.
 *  - onAssigned(lead, member)
 *                       Called after a successful assign with the updated
 *                       lead (assigned_to set) and the selected member, so
 *                       the table can update the row without a reload.
 */

const SEARCH_DEBOUNCE_MS = 300

function formatRole(role) {
  return (role || '').replace(/_/g, ' ')
}

export function AssignLeadModal({ lead, isOpen, onClose, onAssigned }) {
  const [search, setSearch] = useState('')
  const [members, setMembers] = useState([])
  const [loading, setLoading] = useState(false)
  const [loadError, setLoadError] = useState(null)
  const [selected, setSelected] = useState(null)
  const [submitting, setSubmitting] = useState(false)
  const [submitError, setSubmitError] = useState(null)
  const requestIdRef = useRef(0)

  const loadMembers = useCallback(async (query) => {
    const requestId = ++requestIdRef.current
    setLoading(true)
    setLoadError(null)
    try {
      const results = await searchTeamMembers(query)
      if (requestId !== requestIdRef.current) return // stale response
      setMembers(results)
    } catch (err) {
      if (requestId !== requestIdRef.current) return
      setMembers([])
      setLoadError(err?.message || 'Failed to load team members')
    } finally {
      if (requestId === requestIdRef.current) setLoading(false)
    }
  }, [])

  // Reset every time the modal opens for a (possibly different) lead.
  useEffect(() => {
    if (!isOpen) return
    setSearch('')
    setSelected(null)
    setSubmitError(null)
    setSubmitting(false)
  }, [isOpen, lead?.id])

  // Debounced search; also runs on open with the empty query so the
  // dropdown is populated before the admin starts typing.
  useEffect(() => {
    if (!isOpen) return undefined
    const timer = setTimeout(() => loadMembers(search.trim()), SEARCH_DEBOUNCE_MS)
    return () => clearTimeout(timer)
  }, [isOpen, search, loadMembers])

  if (!isOpen || !lead) return null

  function handleSearchChange(e) {
    setSearch(e.target.value)
    // A selection from a previous result set should not be confirmable
    // once the admin starts searching for someone else.
    setSelected(null)
    setSubmitError(null)
  }

  async function handleConfirm() {
    if (!selected || submitting) return
    setSubmitting(true)
    setSubmitError(null)
    try {
      const updated = await assignLead(lead.id, selected.id)
      onAssigned?.({ ...lead, ...updated, assigned_to: updated?.assigned_to ?? selected.id }, selected)
      onClose?.()
    } catch (err) {
      setSubmitError(err?.message || 'Failed to assign this lead. Please try again.')
    } finally {
      setSubmitting(false)
    }
  }

  return (
    <Modal isOpen={isOpen} onClose={onClose} title="Assign Lead">
      <p style={{ fontSize: '13px', color: 'var(--color-text-muted)', marginBottom: '16px' }}>
        Assign <strong>{lead.title}</strong>
        {lead.organization_name ? (
          <>
            {' '}
            at <strong>{lead.organization_name}</strong>
          </>
        ) : null}{' '}
        to a team member. It will appear in their My Leads workspace.
      </p>

      <Input
        label="Search team members"
        aria-label="Search team members"
        type="search"
        placeholder="Search by name or email…"
        value={search}
        onChange={handleSearchChange}
        autoComplete="off"
      />

      <div style={{ marginTop: '12px', minHeight: '120px' }}>
        {loading ? (
          <div
            style={{
              display: 'flex',
              alignItems: 'center',
              gap: '8px',
              padding: '16px 0',
              fontSize: '13px',
              color: 'var(--color-text-muted)',
            }}
          >
            <Spinner size={18} /> Loading team members…
          </div>
        ) : loadError ? (
          <div role="alert" style={{ fontSize: '13px', color: 'var(--color-danger)' }}>
            <p style={{ marginBottom: '8px' }}>{loadError}</p>
            <Button variant="secondary" onClick={() => loadMembers(search.trim())}>
              Retry
            </Button>
          </div>
        ) : members.length === 0 ? (
          <p style={{ fontSize: '13px', color: 'var(--color-text-muted)', padding: '16px 0' }}>
            No active team members match “{search.trim()}”.
          </p>
        ) : (
          <ul
            role="listbox"
            aria-label="Team members"
            style={{
              listStyle: 'none',
              margin: 0,
              padding: 0,
              maxHeight: '240px',
              overflowY: 'auto',
              border: '1px solid var(--color-border)',
              borderRadius: 'var(--radius-md)',
            }}
          >
            {members.map((member) => {
              const isSelected = selected?.id === member.id
              return (
                <li key={member.id}>
                  <button
                    type="button"
                    role="option"
                    aria-selected={isSelected}
                    onClick={() => {
                      setSelected(member)
                      setSubmitError(null)
                    }}
                    style={{
                      display: 'flex',
                      flexDirection: 'column',
                      alignItems: 'flex-start',
                      gap: '2px',
                      width: '100%',
                      padding: '10px 12px',
                      border: 'none',
                      borderBottom: '1px solid var(--color-border)',
                      background: isSelected ? 'var(--color-primary-light)' : 'transparent',
                      color: 'var(--color-text-main)',
                      textAlign: 'left',
                      cursor: 'pointer',
                      font: 'inherit',
                    }}
                  >
                    <span style={{ fontWeight: 600, fontSize: '14px' }}>{member.name}</span>
                    <span style={{ fontSize: '12px', color: 'var(--color-text-muted)' }}>
                      {[member.email, formatRole(member.role)].filter(Boolean).join(' · ')}
                    </span>
                  </button>
                </li>
              )
            })}
          </ul>
        )}
      </div>

      {submitError && (
        <p role="alert" style={{ fontSize: '13px', color: 'var(--color-danger)', marginTop: '12px' }}>
          {submitError}
        </p>
      )}

      <div
        style={{
          display: 'flex',
          justifyContent: 'flex-end',
          gap: '8px',
          marginTop: '20px',
        }}
      >
        <Button variant="secondary" onClick={onClose} disabled={submitting}>
          Cancel
        </Button>
        <Button onClick={handleConfirm} disabled={!selected} isLoading={submitting}>
          Assign Lead
        </Button>
      </div>
    </Modal>
  )
}

export default AssignLeadModal
