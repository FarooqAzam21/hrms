import { useCallback, useEffect, useState } from 'react'
import { Link, useNavigate, useParams } from 'react-router-dom'
import { ArrowLeft, BriefcaseBusiness, Download, FileUp, Plus, Search, Upload, UserRound, Users } from 'lucide-react'
import { ApiError, api } from '../api/client.js'
import { useAuth } from '../context/AuthContext.jsx'

const emptyForm = {
  employee_number: '', first_name: '', middle_name: '', last_name: '', personal_email: '', phone_number: '',
  date_of_birth: '', gender: '', marital_status: '', nationality: '', joining_date: '', employment_type: 'full_time',
  employment_status: 'active', branch_id: '', department_id: '', designation_id: '', reporting_manager_id: '',
  probation_end_date: '', confirmation_date: '', work_location: '', employment_category: '', notes: '', user_id: '',
  skills_text: '', certifications_text: '', education_text: '', experience_text: '', custom_values: {},
}

function textError(error) {
  return error instanceof ApiError ? error.message : (error?.message || 'Something went wrong. Please try again.')
}

function dateValue(value) { return value || '' }
function displayDate(value) { return value ? new Date(`${value}T00:00:00`).toLocaleDateString() : '—' }
function displayName(employee) { return [employee.first_name, employee.middle_name, employee.last_name].filter(Boolean).join(' ') }

export function EmployeeDirectory() {
  const { activeOrganization } = useAuth()
  const organizationId = activeOrganization?.id
  const [query, setQuery] = useState('')
  const [status, setStatus] = useState('')
  const [employmentType, setEmploymentType] = useState('')
  const [page, setPage] = useState(1)
  const [data, setData] = useState({ items: [], total: 0, pages: 0 })
  const [branches, setBranches] = useState([])
  const [departments, setDepartments] = useState([])
  const [designations, setDesignations] = useState([])
  const [sort, setSort] = useState('name')
  const [direction, setDirection] = useState('asc')
  const [selected, setSelected] = useState([])
  const [branchId, setBranchId] = useState('')
  const [departmentId, setDepartmentId] = useState('')
  const [designationId, setDesignationId] = useState('')
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  const load = useCallback(async () => {
    if (!organizationId) return
    setLoading(true); setError('')
    try {
      const params = new globalThis.URLSearchParams({ page: String(page), page_size: '25' })
      if (query.trim()) params.set('q', query.trim())
      if (status) params.set('status', status)
      if (employmentType) params.set('employment_type', employmentType)
      if (branchId) params.set('branch_id', branchId)
      if (departmentId) params.set('department_id', departmentId)
      if (designationId) params.set('designation_id', designationId)
      params.set('sort', sort); params.set('direction', direction)
      const responses = await Promise.allSettled([
        api.request(`/employees?${params}`), api.request('/employees/options'),
      ])
      if (responses[0].status === 'rejected') throw responses[0].reason
      const result = responses[0].value
      const options = responses[1].status === 'fulfilled' ? responses[1].value : { branches: [], departments: [], designations: [] }
      setData(result); setBranches(options.branches); setDepartments(options.departments); setDesignations(options.designations)
      setSelected((current) => current.filter((id) => result.items.some((item) => item.id === id)))
    } catch (requestError) { setError(textError(requestError)) } finally { setLoading(false) }
  }, [page, query, status, employmentType, branchId, departmentId, designationId, sort, direction, organizationId])
  useEffect(() => { load() }, [load])
  const exportCsv = async () => {
    setError('')
    try { const blob = await api.download('/employees/export'); const url = globalThis.URL.createObjectURL(blob); const link = document.createElement('a'); link.href = url; link.download = 'employees.csv'; link.click(); globalThis.URL.revokeObjectURL(url) }
    catch (requestError) { setError(textError(requestError)) }
  }
  const bulkArchive = async () => {
    if (!selected.length || !window.confirm(`Archive ${selected.length} selected employees?`)) return
    setError('')
    try { await api.request('/employees/bulk-archive', { method: 'POST', body: { employee_ids: selected } }); setSelected([]); await load() }
    catch (requestError) { setError(textError(requestError)) }
  }
  return <main className="page employee-page">
    <div className="employee-heading"><div><div className="eyebrow">PEOPLE DIRECTORY</div><h1>Employees</h1><p>Manage employee profiles and employment details for {activeOrganization?.name}.</p></div><div className="employee-actions">{activeOrganization?.permissions?.includes('employees.export') && <button className="secondary-button" onClick={exportCsv} disabled={!data.total}><Download size={16}/> Export CSV</button>}{activeOrganization?.permissions?.includes('employees.create') && <Link className="primary-button" to="/employees/new"><Plus size={17}/> Add employee</Link>}</div></div>
    <section className="employee-stats"><div className="employee-stat"><span className="stat-icon"><Users size={18}/></span><div><small>Employees</small><b>{loading ? '…' : data.total}</b></div></div><div className="employee-stat"><span className="stat-icon green"><BriefcaseBusiness size={18}/></span><div><small>Active in this view</small><b>{loading ? '…' : data.items.filter((item) => item.employment_status === 'active').length}</b></div></div><div className="employee-stat"><span className="stat-icon purple"><UserRound size={18}/></span><div><small>Page</small><b>{page} of {Math.max(data.pages, 1)}</b></div></div></section>
    <section className="panel directory-panel"><div className="directory-toolbar"><label className="employee-search"><Search size={17}/><input aria-label="Search employees" value={query} onChange={(event) => { setQuery(event.target.value); setPage(1) }} placeholder="Search by name, employee number or email"/></label><select aria-label="Employment status" value={status} onChange={(event) => { setStatus(event.target.value); setPage(1) }}><option value="">All statuses</option>{['active', 'on_leave', 'probation', 'terminated'].map((item) => <option key={item} value={item}>{item.replace('_', ' ')}</option>)}</select><select aria-label="Employment type" value={employmentType} onChange={(event) => { setEmploymentType(event.target.value); setPage(1) }}><option value="">All employment types</option>{['full_time', 'part_time', 'contract', 'intern', 'temporary'].map((item) => <option key={item} value={item}>{item.replace('_', ' ')}</option>)}</select><select aria-label="Branch" value={branchId} onChange={(event) => { setBranchId(event.target.value); setPage(1) }}><option value="">All branches</option>{branches.map((branch) => <option key={branch.id} value={branch.id}>{branch.name}</option>)}</select><select aria-label="Department" value={departmentId} onChange={(event) => { setDepartmentId(event.target.value); setPage(1) }}><option value="">All departments</option>{departments.map((item) => <option key={item.id} value={item.id}>{item.name}</option>)}</select><select aria-label="Designation" value={designationId} onChange={(event) => { setDesignationId(event.target.value); setPage(1) }}><option value="">All designations</option>{designations.map((item) => <option key={item.id} value={item.id}>{item.title}</option>)}</select><select aria-label="Sort employees" value={sort} onChange={(event) => setSort(event.target.value)}><option value="name">Name</option><option value="employee_number">Employee number</option><option value="joining_date">Joining date</option><option value="status">Status</option></select><button className="secondary-button" onClick={() => setDirection((value) => value === 'asc' ? 'desc' : 'asc')} aria-label="Toggle sort direction">{direction === 'asc' ? 'A–Z' : 'Z–A'}</button>{activeOrganization?.permissions?.includes('employees.import') && <Link to="/employees/import" className="secondary-button"><FileUp size={16}/> Import</Link>}{selected.length > 0 && activeOrganization?.permissions?.includes('employees.archive') && <button className="secondary-button danger-button" onClick={bulkArchive}>Archive {selected.length}</button>}</div>
      {error && <div className="employee-error" role="alert">{error}<button onClick={load}>Retry</button></div>}
      {loading ? <div className="employee-empty">Loading employees…</div> : data.items.length === 0 ? <div className="employee-empty"><div className="empty-illustration"><Users size={23}/></div><h2>{query || status || employmentType || branchId || departmentId || designationId ? 'No matching employees' : 'Your directory is ready'}</h2><p>{query || status || employmentType || branchId || departmentId || designationId ? 'Try a different search or clear the filters.' : 'Add your first employee to start building your organization directory.'}</p>{!query && !status && !employmentType && !branchId && !departmentId && !designationId && activeOrganization?.permissions?.includes('employees.create') && <Link className="primary-button" to="/employees/new"><Plus size={16}/> Add employee</Link>}</div> : <><div className="employee-table-wrap"><table className="employee-table"><thead><tr>{activeOrganization?.permissions?.includes('employees.archive') && <th><input type="checkbox" aria-label="Select employees on this page" checked={data.items.length > 0 && data.items.every((item) => selected.includes(item.id))} onChange={(event) => setSelected(event.target.checked ? data.items.map((item) => item.id) : [])}/></th>}<th>Employee</th><th>Department</th><th>Designation</th><th>Branch</th><th>Manager</th><th>Status</th><th>Joined</th><th/></tr></thead><tbody>{data.items.map((employee) => <tr key={employee.id}>{activeOrganization?.permissions?.includes('employees.archive') && <td><input type="checkbox" aria-label={`Select ${displayName(employee)}`} checked={selected.includes(employee.id)} onChange={(event) => setSelected((current) => event.target.checked ? [...current, employee.id] : current.filter((id) => id !== employee.id))}/></td>}<td><Link className="employee-cell" to={`/employees/${employee.id}`}><span className="employee-avatar">{employee.first_name?.slice(0, 1)}{employee.last_name?.slice(0, 1)}</span><span><b>{displayName(employee)}</b><small>{employee.employee_number}</small></span></Link></td><td>{employee.department_name || '—'}</td><td>{employee.designation_title || '—'}</td><td>{employee.branch_name || '—'}</td><td>{employee.reporting_manager_name || '—'}</td><td><span className={`status-pill ${employee.employment_status}`}>{employee.employment_status.replace('_', ' ')}</span></td><td>{displayDate(employee.joining_date)}</td><td><Link className="text-link" to={`/employees/${employee.id}`}>View</Link></td></tr>)}</tbody></table></div><div className="table-footer"><span>Showing {(page - 1) * 25 + 1}–{Math.min(page * 25, data.total)} of {data.total}</span><div><button className="secondary-button" disabled={page <= 1} onClick={() => setPage((current) => current - 1)}>Previous</button><button className="secondary-button" disabled={page >= data.pages} onClick={() => setPage((current) => current + 1)}>Next</button></div></div></>}
    </section>
  </main>
}

export function EmployeeEditor() {
  const { employeeId } = useParams()
  const navigate = useNavigate()
  const { activeOrganization } = useAuth()
  const [form, setForm] = useState(emptyForm)
  const [structure, setStructure] = useState({ branches: [], departments: [], designations: [], managers: [], users: [], custom_fields: [] })
  const [loading, setLoading] = useState(Boolean(employeeId))
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState('')
  useEffect(() => {
    let current = true
    Promise.all([api.request('/employees/options')])
      .then(async ([options]) => {
        if (!current) return
        setStructure({ ...options, managers: options.managers.filter((item) => item.id !== employeeId) })
        if (employeeId) { const result = await api.request(`/employees/${employeeId}`); if (current) { const employee = result.employee; setForm({ ...emptyForm, ...Object.fromEntries(Object.keys(emptyForm).filter((key) => !['skills_text', 'certifications_text', 'education_text', 'experience_text'].includes(key)).map((key) => [key, dateValue(employee[key])])), skills_text: (employee.skills || []).join(', '), certifications_text: (employee.certifications || []).map((item) => item.name || '').filter(Boolean).join(', '), education_text: (employee.education || []).map((item) => item.qualification || item.degree || '').filter(Boolean).join(', '), experience_text: (employee.professional_experience || []).map((item) => item.title || item.role || '').filter(Boolean).join(', ') }); setLoading(false) } }
      }).catch((requestError) => { if (current) { setError(textError(requestError)); setLoading(false) } })
    return () => { current = false }
  }, [employeeId])
  const set = (key) => (event) => setForm((value) => ({ ...value, [key]: event.target.value }))
  const submit = async (event) => {
    event.preventDefault(); setError(''); setSaving(true)
    const body = { ...form, skills: form.skills_text.split(',').map((value) => value.trim()).filter(Boolean), certifications: form.certifications_text.split(',').map((name) => name.trim()).filter(Boolean).map((name) => ({ name })), education: form.education_text.split(',').map((qualification) => qualification.trim()).filter(Boolean).map((qualification) => ({ qualification })), professional_experience: form.experience_text.split(',').map((title) => title.trim()).filter(Boolean).map((title) => ({ title })) }
    delete body.skills_text; delete body.certifications_text; delete body.education_text; delete body.experience_text
    for (const key of ['middle_name', 'date_of_birth', 'personal_email', 'phone_number', 'gender', 'marital_status', 'nationality', 'branch_id', 'department_id', 'designation_id', 'reporting_manager_id', 'user_id', 'probation_end_date', 'confirmation_date', 'work_location', 'employment_category', 'notes']) if (!body[key]) body[key] = null
    if (!body.employee_number) delete body.employee_number
    for (const key of ['branch_id', 'department_id', 'designation_id', 'reporting_manager_id']) if (body[key]) body[key] = String(body[key])
    try { const employee = employeeId ? await api.request(`/employees/${employeeId}`, { method: 'PATCH', body }) : await api.request('/employees', { method: 'POST', body }); navigate(`/employees/${employee.id}`) }
    catch (requestError) { setError(textError(requestError)) } finally { setSaving(false) }
  }
  const updateCustomFields = async () => { try { const options = await api.request('/employees/options'); setStructure((current) => ({ ...current, custom_fields: options.custom_fields })) } catch (requestError) { setError(textError(requestError)) } }
  if (loading) return <main className="page"><div className="panel loading-panel">Loading employee…</div></main>
  return <main className="page employee-page"><Link className="back-link" to={employeeId ? `/employees/${employeeId}` : '/employees'}><ArrowLeft size={15}/> Back to {employeeId ? 'profile' : 'directory'}</Link><div className="employee-heading editor-heading"><div><div className="eyebrow">EMPLOYEE RECORD</div><h1>{employeeId ? 'Edit employee' : 'Add employee'}</h1><p>Personal and employment details for your organization.</p></div></div>
    <form className="employee-form panel" onSubmit={submit}><fieldset disabled={saving}><section><h2>Personal information</h2><div className="form-grid"><Field label="First name" required value={form.first_name} onChange={set('first_name')}/><Field label="Middle name" value={form.middle_name} onChange={set('middle_name')}/><Field label="Last name" required value={form.last_name} onChange={set('last_name')}/><Field label="Employee number" hint="Leave blank to generate one" value={form.employee_number} onChange={set('employee_number')}/><Field label="Date of birth" type="date" value={form.date_of_birth} onChange={set('date_of_birth')}/><Field label="Personal email" type="email" value={form.personal_email} onChange={set('personal_email')}/><Field label="Phone number" value={form.phone_number} onChange={set('phone_number')}/><Field label="Nationality" value={form.nationality} onChange={set('nationality')}/><SelectField label="Gender" value={form.gender} onChange={set('gender')} choices={['female', 'male', 'non_binary', 'prefer_not_to_say']}/><SelectField label="Marital status" value={form.marital_status} onChange={set('marital_status')} choices={['single', 'married', 'divorced', 'widowed']}/></div></section>
      <section><h2>Employment information</h2><div className="form-grid"><Field label="Joining date" type="date" required value={form.joining_date} onChange={set('joining_date')}/><SelectField label="Employment type" value={form.employment_type} onChange={set('employment_type')} choices={['full_time', 'part_time', 'contract', 'intern', 'temporary']}/><SelectField label="Status" value={form.employment_status} onChange={set('employment_status')} choices={['active', 'on_leave', 'probation', 'terminated']}/><Field label="Probation end date" type="date" value={form.probation_end_date} onChange={set('probation_end_date')}/><Field label="Confirmation date" type="date" value={form.confirmation_date} onChange={set('confirmation_date')}/><Field label="Work location" value={form.work_location} onChange={set('work_location')}/><Field label="Employment category" value={form.employment_category} onChange={set('employment_category')}/><SelectId label="Branch" value={form.branch_id} onChange={set('branch_id')} choices={structure.branches} labelKey="name"/><SelectId label="Department" value={form.department_id} onChange={set('department_id')} choices={structure.departments} labelKey="name"/><SelectId label="Designation" value={form.designation_id} onChange={set('designation_id')} choices={structure.designations} labelKey="title"/><SelectId label="Reporting manager" value={form.reporting_manager_id} onChange={set('reporting_manager_id')} choices={structure.managers} labelKey={(item) => `${item.first_name} ${item.last_name} · ${item.employee_number}`}/><SelectId label="Linked user account (optional)" value={form.user_id} onChange={set('user_id')} choices={structure.users} labelKey={(item) => `${item.full_name} · ${item.email}`}/></div></section>
      <section><h2>Background and credentials</h2><div className="form-grid"><Field label="Education" value={form.education_text} onChange={set('education_text')} hint="Add qualification names separated by commas"/><Field label="Professional experience" value={form.experience_text} onChange={set('experience_text')} hint="Add role or employer names separated by commas"/><Field label="Skills" value={form.skills_text} onChange={set('skills_text')} hint="Separate entries with commas"/><Field label="Certifications" value={form.certifications_text} onChange={set('certifications_text')} hint="Separate entries with commas"/></div></section>
      <section><h2>Additional information</h2>{structure.custom_fields.length > 0 && <div className="form-grid">{structure.custom_fields.map((field) => <CustomFieldInput key={field.id} field={field} value={form.custom_values?.[field.key]} onChange={(value) => setForm((current) => ({ ...current, custom_values: { ...current.custom_values, [field.key]: value } }))}/>)}</div>}<label className="employee-field notes-field">Employee notes<textarea rows="4" maxLength="10000" value={form.notes} onChange={set('notes')} placeholder="Optional notes for authorized HR users"/></label>{activeOrganization?.permissions?.includes('employees.update') && <CustomFieldManager onCreated={updateCustomFields}/>}</section></fieldset>
      {error && <div className="employee-error" role="alert">{error}</div>}<div className="form-actions"><Link to={employeeId ? `/employees/${employeeId}` : '/employees'} className="secondary-button">Cancel</Link><button className="primary-button" disabled={saving}>{saving ? 'Saving…' : employeeId ? 'Save changes' : 'Create employee'}</button></div></form>
  </main>
}

function Field({ label, value, onChange, type = 'text', required = false, hint }) { return <label className="employee-field">{label}{required && <span className="required-mark"> *</span>}<input type={type} value={value || ''} onChange={onChange} required={required}/>{hint && <small>{hint}</small>}</label> }
function SelectField({ label, value, onChange, choices }) { return <label className="employee-field">{label}<select value={value || ''} onChange={onChange}><option value="">Select {label.toLowerCase()}</option>{choices.map((choice) => <option key={choice} value={choice}>{choice.replaceAll('_', ' ')}</option>)}</select></label> }
function SelectId({ label, value, onChange, choices, labelKey }) { return <label className="employee-field">{label}<select value={value || ''} onChange={onChange}><option value="">Unassigned</option>{choices.map((item) => <option key={item.id} value={item.id}>{typeof labelKey === 'function' ? labelKey(item) : item[labelKey]}</option>)}</select></label> }

function CustomFieldInput({ field, value, onChange }) {
  if (field.data_type === 'boolean') return <label className="custom-checkbox"><input type="checkbox" checked={Boolean(value)} onChange={(event) => onChange(event.target.checked)}/>{field.label}{field.required && <span className="required-mark"> *</span>}</label>
  const type = field.data_type === 'number' ? 'number' : field.data_type === 'date' ? 'date' : 'text'
  return <Field label={field.label} type={type} value={value} required={field.required} onChange={(event) => onChange(field.data_type === 'number' ? (event.target.value === '' ? null : Number(event.target.value)) : event.target.value || null)}/>
}

function CustomFieldManager({ onCreated }) {
  const [open, setOpen] = useState(false)
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState('')
  const [value, setValue] = useState({ key: '', label: '', data_type: 'text', required: false })
  const submit = async (event) => { event.preventDefault(); setSaving(true); setError(''); try { await api.request('/employees/custom-fields', { method: 'POST', body: { ...value, options: [] } }); setValue({ key: '', label: '', data_type: 'text', required: false }); setOpen(false); await onCreated() } catch (requestError) { setError(textError(requestError)) } finally { setSaving(false) } }
  if (!open) return <button type="button" className="text-link custom-field-open" onClick={() => setOpen(true)}>+ Configure an organization custom field</button>
  return <form className="custom-field-create" onSubmit={submit}><b>Configure a custom field</b><div><input aria-label="Custom field key" pattern="[a-z][a-z0-9_]{1,79}" placeholder="field_key" required value={value.key} onChange={(event) => setValue((old) => ({ ...old, key: event.target.value }))}/><input aria-label="Custom field label" placeholder="Field label" required value={value.label} onChange={(event) => setValue((old) => ({ ...old, label: event.target.value }))}/><select aria-label="Custom field type" value={value.data_type} onChange={(event) => setValue((old) => ({ ...old, data_type: event.target.value }))}>{['text', 'number', 'date', 'boolean'].map((item) => <option key={item}>{item}</option>)}</select><label className="custom-checkbox"><input type="checkbox" checked={value.required} onChange={(event) => setValue((old) => ({ ...old, required: event.target.checked }))}/>Required</label></div>{error && <small className="inline-error">{error}</small>}<button className="secondary-button" disabled={saving}>{saving ? 'Saving…' : 'Add field'}</button></form>
}

export function EmployeeProfile() {
  const { employeeId } = useParams()
  const navigate = useNavigate()
  const { activeOrganization } = useAuth()
  const organizationId = activeOrganization?.id
  const [profile, setProfile] = useState(null)
  const [documents, setDocuments] = useState([])
  const [history, setHistory] = useState([])
  const [tab, setTab] = useState('Overview')
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const [documentCategory, setDocumentCategory] = useState('other')
  const [documentExpires, setDocumentExpires] = useState('')
  const [preview, setPreview] = useState(null)
  const load = useCallback(async () => {
    if (!organizationId) return
    setError('')
    try {
      const result = await api.request(`/employees/${employeeId}`)
      setProfile(result)
      const [docs, events] = await Promise.allSettled([api.request(`/employees/${employeeId}/documents`), api.request(`/employees/${employeeId}/history`)])
      setDocuments(docs.status === 'fulfilled' ? docs.value : [])
      setHistory(events.status === 'fulfilled' ? events.value : [])
    } catch (requestError) { setError(textError(requestError)) }
  }, [employeeId, organizationId])
  useEffect(() => { load() }, [load])
  const upload = async (event) => { const file = event.target.files?.[0]; if (!file) return; setBusy(true); setError(''); try { const params = new globalThis.URLSearchParams({ category: documentCategory }); if (documentExpires) params.set('expires_on', documentExpires); await api.request(`/employees/${employeeId}/documents?${params}`, { method: 'POST', body: (() => { const data = new FormData(); data.append('upload', file); return data })() }); await load() } catch (requestError) { setError(textError(requestError)) } finally { setBusy(false); event.target.value = '' } }
  const download = async (document) => { try { const blob = await api.download(`/employees/${employeeId}/documents/${document.id}`); const url = globalThis.URL.createObjectURL(blob); const link = window.document.createElement('a'); link.href = url; link.download = document.original_filename; link.click(); globalThis.URL.revokeObjectURL(url) } catch (requestError) { setError(textError(requestError)) } }
  const openPreview = async (document) => { try { const blob = await api.download(`/employees/${employeeId}/documents/${document.id}`); setPreview({ url: globalThis.URL.createObjectURL(blob), type: document.mime_type, name: document.original_filename }) } catch (requestError) { setError(textError(requestError)) } }
  const deleteDocument = async (document) => { if (!window.confirm(`Delete ${document.original_filename}?`)) return; try { await api.request(`/employees/${employeeId}/documents/${document.id}`, { method: 'DELETE' }); await load() } catch (requestError) { setError(textError(requestError)) } }
  const archive = async () => { if (!window.confirm(`Archive ${displayName(profile.employee)}?`)) return; setBusy(true); try { await api.request(`/employees/${employeeId}/archive`, { method: 'POST' }); navigate('/employees') } catch (requestError) { setError(textError(requestError)) } finally { setBusy(false) } }
  const reactivate = async () => { setBusy(true); setError(''); try { await api.request(`/employees/${employeeId}/reactivate`, { method: 'POST' }); await load() } catch (requestError) { setError(textError(requestError)) } finally { setBusy(false) } }
  if (error && !profile) return <main className="page"><div className="employee-error" role="alert">{error}<Link to="/employees">Return to directory</Link></div></main>
  if (!profile) return <main className="page"><div className="panel loading-panel">Loading employee profile…</div></main>
  const employee = profile.employee
  const permissions = activeOrganization?.permissions || []
  const tabs = ['Overview', 'Personal', 'Employment', 'Contact', ...(permissions.includes('employees.documents.view') ? ['Documents'] : []), ...(permissions.includes('employees.history.view') ? ['History'] : []), 'Emergency contacts', 'Notes']
  return <main className="page employee-page"><Link className="back-link" to="/employees"><ArrowLeft size={15}/> Employee directory</Link>{error && <div className="employee-error" role="alert">{error}</div>}
    <section className="employee-profile-header"><div className="profile-avatar">{employee.first_name?.slice(0, 1)}{employee.last_name?.slice(0, 1)}</div><div className="profile-identity"><div className="eyebrow">{employee.employee_number}</div><h1>{displayName(employee)}</h1><p>{[employee.designation_title, employee.department_name, employee.branch_name].filter(Boolean).join(' · ') || 'Employee'} · {activeOrganization?.name}</p></div><span className={`status-pill ${employee.employment_status}`}>{employee.employment_status.replace('_', ' ')}</span><div className="profile-actions">{permissions.includes('employees.update') && !employee.archived_at && <Link className="secondary-button" to={`/employees/${employeeId}/edit`}>Edit profile</Link>}{permissions.includes('employees.archive') && !employee.archived_at && <button className="secondary-button danger-button" onClick={archive} disabled={busy}>Archive</button>}{permissions.includes('employees.update') && employee.archived_at && <button className="secondary-button" onClick={reactivate} disabled={busy}>{busy ? 'Reactivating…' : 'Reactivate'}</button>}</div></section>
    <nav className="profile-tabs" aria-label="Employee profile sections">{tabs.map((item) => <button key={item} className={tab === item ? 'active' : ''} onClick={() => setTab(item)}>{item}</button>)}</nav>
    <section className="profile-content">
      {tab === 'Overview' && <div className="profile-grid"><div className="panel profile-card"><h2>Employment summary</h2><Info label="Employee number" value={employee.employee_number}/><Info label="Joining date" value={displayDate(employee.joining_date)}/><Info label="Employment type" value={employee.employment_type.replaceAll('_', ' ')}/><Info label="Work location" value={employee.work_location}/><Info label="Employment category" value={employee.employment_category}/></div><div className="panel profile-card"><h2>Contact</h2><Info label="Work email" value={employee.personal_email}/><Info label="Phone" value={employee.phone_number}/>{profile.addresses.map((address) => <Info key={address.id} label={`${address.address_type} address`} value={`${address.line1}, ${address.city}, ${address.country}`}/>)}</div><div className="panel profile-card"><h2>Emergency contacts</h2>{profile.emergency_contacts.length ? profile.emergency_contacts.map((contact) => <Info key={contact.id} label={contact.relationship} value={`${contact.full_name} · ${contact.phone_number}`}/>) : <p className="muted-note">No emergency contacts added.</p>}</div></div>}
      {tab === 'Personal' && <div className="panel profile-card profile-details"><h2>Personal information</h2><Info label="First name" value={employee.first_name}/><Info label="Middle name" value={employee.middle_name}/><Info label="Last name" value={employee.last_name}/><Info label="Date of birth" value={displayDate(employee.date_of_birth)}/><Info label="Gender" value={employee.gender}/><Info label="Marital status" value={employee.marital_status}/><Info label="Nationality" value={employee.nationality}/><Info label="Personal email" value={employee.personal_email}/><Info label="Phone" value={employee.phone_number}/></div>}
      {tab === 'Employment' && <div className="panel profile-card profile-details"><h2>Employment information</h2><Info label="Status" value={employee.employment_status}/><Info label="Type" value={employee.employment_type}/><Info label="Joining date" value={displayDate(employee.joining_date)}/><Info label="Probation end" value={displayDate(employee.probation_end_date)}/><Info label="Confirmation date" value={displayDate(employee.confirmation_date)}/><Info label="Branch" value={employee.branch_name}/><Info label="Department" value={employee.department_name}/><Info label="Designation" value={employee.designation_title}/><Info label="Reporting manager" value={employee.reporting_manager_name}/><Info label="Work location" value={employee.work_location}/><Info label="Employment category" value={employee.employment_category}/><Info label="Skills" value={employee.skills.join(', ')}/><Info label="Certifications" value={employee.certifications.map((item) => item.name || JSON.stringify(item)).join(', ')}/><Info label="Education" value={employee.education.map((item) => item.qualification || item.degree || JSON.stringify(item)).join(', ')}/><Info label="Prior experience" value={employee.professional_experience.map((item) => item.title || item.role || JSON.stringify(item)).join(', ')}/></div>}
      {tab === 'Contact' && <div className="profile-grid"><div className="panel profile-card"><h2>Addresses</h2>{['current', 'permanent'].map((type) => <AddressEditor key={type} employeeId={employeeId} address={profile.addresses.find((item) => item.address_type === type)} type={type} onSaved={load} canEdit={permissions.includes('employees.update')}/>)}</div></div>}
      {tab === 'Emergency contacts' && <div className="panel profile-card"><div className="panel-heading"><h2>Emergency contacts</h2><EmergencyContactForm employeeId={employeeId} onSaved={load} canEdit={permissions.includes('employees.update')}/></div>{profile.emergency_contacts.length ? profile.emergency_contacts.map((contact) => <div className="emergency-contact-row" key={contact.id}><div className="employee-avatar">{contact.full_name.slice(0, 1)}</div><div><b>{contact.full_name}</b><small>{contact.relationship}{contact.is_primary ? ' · Primary contact' : ''}</small></div><span>{contact.phone_number}</span>{contact.email && <span>{contact.email}</span>}</div>) : <div className="employee-empty compact-empty"><p>No emergency contacts added.</p></div>}</div>}
      {tab === 'Documents' && permissions.includes('employees.documents.view') && <div className="panel profile-card"><div className="panel-heading"><div><h2>Documents</h2><p>Private files are accessible only to authorized organization members.</p></div><div className="doc-upload-actions">{permissions.includes('employees.documents.upload') && <><select aria-label="Document category" value={documentCategory} onChange={(event) => setDocumentCategory(event.target.value)}>{['contract', 'identity', 'education', 'experience', 'certification', 'other'].map((item) => <option key={item}>{item}</option>)}</select><input aria-label="Document expiry date" type="date" value={documentExpires} onChange={(event) => setDocumentExpires(event.target.value)}/><label className="primary-button file-button"><Upload size={16}/>{busy ? 'Uploading…' : 'Upload document'}<input type="file" accept=".pdf,.png,.jpg,.jpeg" onChange={upload} disabled={busy}/></label></>}</div></div>{documents.length ? <div className="document-list">{documents.map((item) => <div className="document-row" key={item.id}><span className="document-icon">{item.mime_type === 'application/pdf' ? 'PDF' : 'IMG'}</span><div><b>{item.original_filename}</b><small>{item.category} · {(item.size_bytes / 1024).toFixed(0)} KB · expires {displayDate(item.expires_on)}</small></div><button className="text-link" onClick={() => openPreview(item)}>Preview</button><button className="text-link" onClick={() => download(item)}><Download size={15}/> Download</button>{permissions.includes('employees.documents.delete') && <button className="text-link danger-button" onClick={() => deleteDocument(item)}>Delete</button>}</div>)}</div> : <div className="employee-empty compact-empty"><p>No documents have been uploaded.</p></div>}</div>}
      {tab === 'History' && permissions.includes('employees.history.view') && <div className="panel profile-card"><div className="panel-heading"><h2>Employment history</h2>{permissions.includes('employees.update') && <HistoryForm employeeId={employeeId} onSaved={load}/>}</div>{history.length ? <ol className="history-timeline">{history.map((item) => <li key={item.id}><span className="timeline-dot"/><div><b>{item.change_type.replaceAll('.', ' ').replaceAll('_', ' ')}</b><small>{displayDate(item.effective_date)}{item.reason ? ` · ${item.reason}` : ''}</small><p>{Object.entries(item.new_value || {}).map(([key, value]) => `${key.replaceAll('_', ' ')}: ${value}`).join(' · ')}</p></div></li>)}</ol> : <div className="employee-empty compact-empty"><p>No employment changes have been recorded.</p></div>}</div>}
      {tab === 'Notes' && <div className="panel profile-card"><h2>Employee notes</h2><p className="employee-notes">{employee.notes || 'No notes have been added.'}</p>{Object.keys(employee.custom_values || {}).length > 0 && <><h2>Additional information</h2>{Object.entries(employee.custom_values).map(([key, value]) => <Info key={key} label={key.replaceAll('_', ' ')} value={String(value)}/>)}</>}</div>}
    </section>
    {preview && <div className="document-preview-backdrop" role="presentation" onClick={() => { globalThis.URL.revokeObjectURL(preview.url); setPreview(null) }}><section className="document-preview" role="dialog" aria-modal="true" aria-label={`Preview ${preview.name}`} onClick={(event) => event.stopPropagation()}><div><b>{preview.name}</b><button className="secondary-button" onClick={() => { globalThis.URL.revokeObjectURL(preview.url); setPreview(null) }}>Close</button></div>{preview.type.startsWith('image/') ? <img src={preview.url} alt={preview.name}/> : <iframe src={preview.url} title={preview.name}/>}</section></div>}
  </main>
}

function AddressEditor({ employeeId, address, type, onSaved, canEdit }) {
  const [editing, setEditing] = useState(false)
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState('')
  const [value, setValue] = useState({ line1: '', line2: '', city: '', state: '', postal_code: '', country: '', ...address })
  const set = (key) => (event) => setValue((old) => ({ ...old, [key]: event.target.value }))
  const submit = async (event) => { event.preventDefault(); setSaving(true); setError(''); try { await api.request(`/employees/${employeeId}/addresses`, { method: 'PUT', body: { ...value, address_type: type } }); setEditing(false); await onSaved() } catch (requestError) { setError(textError(requestError)) } finally { setSaving(false) } }
  return <div className="address-editor"><div className="address-title"><b>{type} address</b>{canEdit && <button className="text-link" onClick={() => setEditing((old) => !old)}>{editing ? 'Cancel' : address ? 'Edit' : 'Add address'}</button>}</div>{address && !editing && <p className="address-line">{address.line1}{address.line2 ? `, ${address.line2}` : ''}, {address.city}{address.state ? `, ${address.state}` : ''} {address.postal_code || ''}, {address.country}</p>}{!address && !editing && <p className="muted-note">No {type} address added.</p>}{editing && <form className="mini-form" onSubmit={submit}><input aria-label="Address line 1" placeholder="Address line 1" required value={value.line1} onChange={set('line1')}/><input aria-label="Address line 2" placeholder="Address line 2" value={value.line2 || ''} onChange={set('line2')}/><div><input aria-label="City" placeholder="City" required value={value.city} onChange={set('city')}/><input aria-label="State" placeholder="State / province" value={value.state || ''} onChange={set('state')}/></div><div><input aria-label="Postal code" placeholder="Postal code" value={value.postal_code || ''} onChange={set('postal_code')}/><input aria-label="Country" placeholder="Country" required value={value.country} onChange={set('country')}/></div>{error && <small className="inline-error">{error}</small>}<button className="secondary-button" disabled={saving}>{saving ? 'Saving…' : 'Save address'}</button></form>}</div>
}

function EmergencyContactForm({ employeeId, onSaved, canEdit }) {
  const [open, setOpen] = useState(false)
  const [error, setError] = useState('')
  const [saving, setSaving] = useState(false)
  const [value, setValue] = useState({ full_name: '', relationship: '', phone_number: '', email: '' })
  if (!canEdit) return null
  const set = (key) => (event) => setValue((old) => ({ ...old, [key]: event.target.value }))
  const submit = async (event) => { event.preventDefault(); setSaving(true); setError(''); try { await api.request(`/employees/${employeeId}/emergency-contacts`, { method: 'POST', body: { ...value, email: value.email || null } }); setValue({ full_name: '', relationship: '', phone_number: '', email: '' }); setOpen(false); await onSaved() } catch (requestError) { setError(textError(requestError)) } finally { setSaving(false) } }
  return <div className="emergency-editor">{open ? <form className="mini-form" onSubmit={submit}><input aria-label="Contact name" placeholder="Full name" required value={value.full_name} onChange={set('full_name')}/><div><input aria-label="Relationship" placeholder="Relationship" required value={value.relationship} onChange={set('relationship')}/><input aria-label="Phone" placeholder="Phone number" required value={value.phone_number} onChange={set('phone_number')}/></div><input aria-label="Email" type="email" placeholder="Email (optional)" value={value.email} onChange={set('email')}/>{error && <small className="inline-error">{error}</small>}<div><button className="secondary-button" type="button" onClick={() => setOpen(false)}>Cancel</button><button className="primary-button" disabled={saving}>{saving ? 'Saving…' : 'Add contact'}</button></div></form> : <button className="text-link" onClick={() => setOpen(true)}>+ Add emergency contact</button>}</div>
}

function HistoryForm({ employeeId, onSaved }) {
  const [open, setOpen] = useState(false)
  const [error, setError] = useState('')
  const [saving, setSaving] = useState(false)
  const [value, setValue] = useState({ change_type: 'promotion', effective_date: new Date().toISOString().slice(0, 10), reason: '' })
  const submit = async (event) => { event.preventDefault(); setSaving(true); setError(''); try { await api.request(`/employees/${employeeId}/history`, { method: 'POST', body: { ...value, previous_value: {}, new_value: { note: value.reason } } }); setOpen(false); await onSaved() } catch (requestError) { setError(textError(requestError)) } finally { setSaving(false) } }
  if (!open) return <button className="secondary-button" onClick={() => setOpen(true)}>Record change</button>
  return <form className="history-form" onSubmit={submit}><select aria-label="Change type" value={value.change_type} onChange={(event) => setValue((old) => ({ ...old, change_type: event.target.value }))}>{['promotion', 'transfer', 'confirmation', 'status_change', 'manager_change', 'other'].map((item) => <option key={item}>{item}</option>)}</select><input aria-label="Effective date" type="date" required value={value.effective_date} onChange={(event) => setValue((old) => ({ ...old, effective_date: event.target.value }))}/><input aria-label="Reason" placeholder="Reason" value={value.reason} onChange={(event) => setValue((old) => ({ ...old, reason: event.target.value }))}/>{error && <small className="inline-error">{error}</small>}<button className="primary-button" disabled={saving}>{saving ? 'Saving…' : 'Save'}</button></form>
}

function Info({ label, value }) { return <div className="info-row"><span>{label}</span><b>{value || '—'}</b></div> }

export function EmployeeImport() {
  const [file, setFile] = useState(null)
  const [job, setJob] = useState(null)
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState('')
  const preview = async () => { if (!file) return; setLoading(true); setError(''); try { const body = new FormData(); body.append('upload', file); setJob(await api.request('/employees/import/preview', { method: 'POST', body })) } catch (requestError) { setError(textError(requestError)) } finally { setLoading(false) } }
  const confirm = async () => { setLoading(true); setError(''); try { setJob(await api.request(`/employees/import/${job.id}/confirm`, { method: 'POST' })) } catch (requestError) { setError(textError(requestError)) } finally { setLoading(false) } }
  const downloadTemplate = async () => { try { const blob = await api.download('/employees/import-template'); const url = globalThis.URL.createObjectURL(blob); const link = document.createElement('a'); link.href = url; link.download = 'employee-import-template.csv'; link.click(); globalThis.URL.revokeObjectURL(url) } catch (requestError) { setError(textError(requestError)) } }
  const downloadErrors = async () => { try { const blob = await api.download(`/employees/import/${job.id}/errors`); const url = globalThis.URL.createObjectURL(blob); const link = document.createElement('a'); link.href = url; link.download = 'employee-import-errors.csv'; link.click(); globalThis.URL.revokeObjectURL(url) } catch (requestError) { setError(textError(requestError)) } }
  return <main className="page employee-page"><Link className="back-link" to="/employees"><ArrowLeft size={15}/> Employee directory</Link><div className="employee-heading"><div><div className="eyebrow">DIRECTORY TOOLS</div><h1>Import employees</h1><p>Validate a CSV or Excel file before importing records.</p></div><button className="secondary-button" onClick={downloadTemplate}><Download size={16}/> Download template</button></div>
    {error && <div className="employee-error" role="alert">{error}</div>}<section className="panel import-panel"><div className="import-steps"><span className={!job ? 'active' : 'complete'}>1 <b>Upload file</b></span><i/><span className={job ? 'active' : ''}>2 <b>Review rows</b></span><i/><span className={job?.status === 'completed' ? 'complete' : ''}>3 <b>Import</b></span></div>{!job ? <div className="upload-zone"><FileUp size={27}/><h2>Choose an employee file</h2><p>CSV or XLSX, up to 5 MB and 5,000 employees.</p><label className="secondary-button">Browse files<input type="file" accept=".csv,.xlsx" onChange={(event) => setFile(event.target.files?.[0] || null)}/></label>{file && <p className="selected-file">{file.name}</p>}<button className="primary-button" disabled={!file || loading} onClick={preview}>{loading ? 'Validating…' : 'Preview import'}</button></div> : <><div className={`import-result ${job.failed_rows ? 'has-errors' : ''}`}><b>{job.status === 'completed' ? 'Import complete' : job.failed_rows ? 'Review row errors' : 'Ready to import'}</b><span>{job.status === 'completed' ? `${job.imported_rows} employees added.` : `${job.total_rows} rows · ${job.failed_rows} with errors`}</span></div><div className="import-preview-list">{job.row_results?.slice(0, 25).map((row) => <div className="import-preview-row" key={row.row}><span>Row {row.row}</span><b>{row.values.first_name} {row.values.last_name}</b>{row.errors.length ? <small>{row.errors.join(' · ')}</small> : <small className="valid-row">Ready</small>}</div>)}</div>{job.row_results?.length > 25 && <p className="muted-note">Showing the first 25 rows. All rows are validated.</p>}<div className="form-actions">{job.failed_rows > 0 && <button className="secondary-button" onClick={downloadErrors}><Download size={15}/> Download errors</button>}<button className="primary-button" disabled={loading || Boolean(job.failed_rows) || job.status === 'completed'} onClick={confirm}>{loading ? 'Importing…' : job.status === 'completed' ? 'Imported' : 'Confirm import'}</button></div></>}</section>
  </main>
}
