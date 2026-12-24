import { useCallback, useEffect, useMemo, useState } from 'react'
import { Link, Navigate, NavLink, Route, Routes, useLocation, useNavigate } from 'react-router-dom'
import { useForm } from 'react-hook-form'
import { zodResolver } from '@hookform/resolvers/zod'
import { z } from 'zod'
import { Activity, Bell, Building2, CalendarDays, ChevronDown, CircleHelp, Clock3, CreditCard, LayoutDashboard, LogOut, Menu, Search, Settings, ShieldCheck, Sparkles, Users, X } from 'lucide-react'
import { ApiError, api } from './api/client.js'
import { useAuth } from './context/AuthContext.jsx'
import { EmployeeDirectory, EmployeeEditor, EmployeeImport, EmployeeProfile } from './pages/Employees.jsx'
import { AttendancePage, LeavePage, OvertimePage, ShiftsPage } from './pages/Workforce.jsx'
import PayrollPage from './pages/Payroll.jsx'

const modules = [
  { label: 'Employees', path: '/employees', icon: Users, permission: 'employees.view' },
  { label: 'Attendance', path: '/attendance', icon: Clock3, permission: 'attendance.view' },
  { label: 'Leave Management', path: '/leave', icon: CalendarDays, permission: 'leave.view' },
  { label: 'Shifts', path: '/shifts', icon: Clock3, permission: 'shifts.view' },
  { label: 'Overtime', path: '/overtime', icon: Clock3, permission: 'overtime.view' },
  { label: 'Payroll', path: '/payroll', icon: CreditCard, permission: ['payroll.read', 'payroll.manage', 'payroll.salary.manage', 'payroll.tax.manage', 'payroll.statutory.manage', 'payroll.approve', 'payroll.finalize', 'payroll.correct', 'payroll.loan.manage', 'payroll.reimbursement.manage', 'payroll.reimbursement.submit', 'payroll.payslip.self'] },
  { label: 'Recruitment', path: '/recruitment', icon: Search, permission: 'recruitment.read' },
  { label: 'Performance', path: '/performance', icon: Activity, permission: 'performance.read' },
  { label: 'Lifecycle', path: '/lifecycle', icon: Sparkles, permission: 'lifecycle.read' },
  { label: 'AI Intelligence', path: '/ai', icon: Sparkles, permission: 'analytics.read' },
  { label: 'Reports', path: '/reports', icon: Activity, permission: 'analytics.read' },
]

function ProtectedApp() {
  const { user, loading } = useAuth()
  const location = useLocation()
  if (loading) return <div className="full-loading">Restoring your secure session…</div>
  if (!user) return <Navigate to="/login" replace state={{ from: location.pathname }} />
  return <Workspace />
}

function Sidebar({ close }) {
  const { user, activeOrganization, logout } = useAuth()
  const permissions = activeOrganization?.permissions || []
  const canManage = permissions.includes('organization.manage')
  return <aside className="sidebar">
    <div className="brand"><div className="brand-mark"><Building2 size={19}/></div><div><b>people<span>ops</span></b><small>PEOPLE PLATFORM</small></div><button className="mobile-close" onClick={close}><X size={18}/></button></div>
    <OrganizationPicker/>
    <div className="nav-label">WORKSPACE</div>
    <nav>
      <NavLink to="/" end onClick={close} className={({isActive})=>`nav-link ${isActive?'active':''}`}><LayoutDashboard size={17}/><span>Dashboard</span></NavLink>
      {modules.filter((item)=>hasPermission(permissions,item.permission)).map(({label,path,icon:Icon})=><NavLink key={path} to={path} onClick={close} className={({isActive})=>`nav-link ${isActive?'active':''}`}><Icon size={17}/><span>{label}</span>{['/payroll','/recruitment','/performance','/lifecycle','/ai','/reports'].includes(path)&&<span className="soon">Soon</span>}</NavLink>)}
    </nav>
    {canManage&&<><div className="nav-label settings-label">ADMINISTRATION</div><NavLink to="/settings/roles" onClick={close} className={({isActive})=>`nav-link ${isActive?'active':''}`}><ShieldCheck size={17}/><span>Roles & access</span></NavLink></>}
    <div className="sidebar-bottom"><div className="help-card"><div className="help-icon"><CircleHelp size={16}/></div><b>Need a hand?</b><p>Visit our help center to get started.</p><button type="button">Explore help center <span>↗</span></button></div>
      <div className="user-row"><div className="avatar">{initials(user?.full_name)}</div><span className="user-info"><b>{user?.full_name}</b><small>{activeOrganization?.roles?.join(', ') || 'Member'}</small></span><button className="icon-button" title="Sign out" onClick={logout}><LogOut size={17}/></button></div>
    </div>
  </aside>
}

function OrganizationPicker() {
  const { organizations, activeOrganization, switchOrganization } = useAuth()
  const [open, setOpen] = useState(false)
  const [error, setError] = useState('')
  return <div className="org-picker-wrap">
    <button className="org-switch" onClick={()=>setOpen((v)=>!v)} aria-expanded={open}>
      <div className="org-avatar">{activeOrganization?.name?.slice(0,1)?.toUpperCase() || '?'}</div>
      <div className="org-copy"><b>{activeOrganization?.name || 'Choose workspace'}</b><small>{organizations.length} {organizations.length===1?'workspace':'workspaces'}</small></div><ChevronDown size={15}/>
    </button>
    {open&&<div className="org-menu">{organizations.map((org)=><button key={org.id} className={org.id===activeOrganization?.id?'selected':''} onClick={async()=>{try{setError('');await switchOrganization(org.id);setOpen(false)}catch(e){setError(e.message)}}}><span className="org-avatar">{org.name.slice(0,1).toUpperCase()}</span><span><b>{org.name}</b><small>{org.roles.join(', ')||'Member'}</small></span></button>)}{error&&<p role="alert" className="form-error">{error}</p>}</div>}
  </div>
}

function Topbar({ title, onMenu }) {
  const { user } = useAuth()
  return <header className="topbar"><div className="top-left"><button className="menu-toggle" onClick={onMenu}><Menu size={20}/></button><span className="crumb">Workspace</span><span className="slash">/</span><b>{title}</b></div><div className="top-actions"><button className="searchbox"><Search size={16}/><span>Search anything...</span><kbd>⌘ K</kbd></button><button className="icon-button notification" aria-label="Notifications"><Bell size={18}/></button><div className="top-divider"/><div className="avatar small-avatar">{initials(user?.full_name)}</div></div></header>
}

function Workspace() {
  const [mobileOpen, setMobileOpen] = useState(false)
  const location = useLocation()
  const title = useMemo(()=>location.pathname==='/'?'Dashboard':location.pathname.startsWith('/settings')?'Roles & access':modules.find((m)=>location.pathname.startsWith(m.path))?.label||'Workspace',[location.pathname])
  return <div className="app-shell"><Sidebar close={()=>setMobileOpen(false)}/>{mobileOpen&&<div className="scrim" onClick={()=>setMobileOpen(false)}/>}<div className="main-area"><Topbar title={title} onMenu={()=>setMobileOpen(true)}/><Routes>
    <Route path="/" element={<Dashboard/>}/>
    <Route path="/employees" element={<RequirePermission permission="employees.view"><EmployeeDirectory/></RequirePermission>}/>
    <Route path="/employees/new" element={<RequirePermission permission="employees.create"><EmployeeEditor/></RequirePermission>}/>
    <Route path="/employees/import" element={<RequirePermission permission="employees.import"><EmployeeImport/></RequirePermission>}/>
    <Route path="/employees/:employeeId/edit" element={<RequirePermission permission="employees.update"><EmployeeEditor/></RequirePermission>}/>
    <Route path="/employees/:employeeId" element={<RequirePermission permission="employees.view"><EmployeeProfile/></RequirePermission>}/>
    <Route path="/attendance" element={<RequirePermission permission="attendance.view"><AttendancePage/></RequirePermission>}/>
    <Route path="/leave" element={<RequirePermission permission="leave.view"><LeavePage/></RequirePermission>}/>
    <Route path="/shifts" element={<RequirePermission permission="shifts.view"><ShiftsPage/></RequirePermission>}/>
    <Route path="/overtime" element={<RequirePermission permission="overtime.view"><OvertimePage/></RequirePermission>}/>
    <Route path="/payroll" element={<RequirePermission permission={['payroll.read','payroll.manage','payroll.salary.manage','payroll.tax.manage','payroll.statutory.manage','payroll.approve','payroll.finalize','payroll.correct','payroll.loan.manage','payroll.reimbursement.manage','payroll.reimbursement.submit','payroll.payslip.self']}><PayrollPage/></RequirePermission>}/>
    <Route path="/settings/roles" element={<RequirePermission permission="organization.manage"><RoleManager/></RequirePermission>}/>
    {modules.filter(({path})=>!['/employees','/attendance','/leave','/shifts','/overtime','/payroll'].includes(path)).map(({path,label,permission})=><Route key={path} path={path} element={<RequirePermission permission={permission}><ComingSoon title={label}/></RequirePermission>}/>)}
    <Route path="*" element={<Navigate to="/" replace/>}/>
  </Routes></div></div>
}

function RequirePermission({permission,children}) {
  const {activeOrganization}=useAuth()
  if(!hasPermission(activeOrganization?.permissions || [],permission)) return <div className="page"><div className="panel denied-panel"><ShieldCheck/><h2>Access not granted</h2><p>Your role does not include this permission in the selected organization.</p></div></div>
  return children
}

function hasPermission(grants, requirement) {
  return Array.isArray(requirement) ? requirement.some((key) => grants.includes(key)) : grants.includes(requirement)
}

function Dashboard() {
  const {user,activeOrganization}=useAuth()
  const today=new Intl.DateTimeFormat(undefined,{weekday:'long',month:'long',day:'numeric',year:'numeric'}).format(new Date()).toUpperCase()
  return <div className="page"><div className="welcome-row"><div><div className="eyebrow">{today}</div><h1>Good morning, {user?.full_name?.split(' ')[0]} <span>✳</span></h1><p>Here’s what’s happening across {activeOrganization?.name || 'your workspace'} today.</p></div><Link className="primary-button" to="/settings/roles"><span>＋</span> Manage access</Link></div>
    <div className="notice"><div className="notice-symbol"><Sparkles size={17}/></div><div><b>Your workspace is ready to grow</b><p>Set up your team’s access before enabling HR modules.</p></div><Link to="/settings/roles">Review roles <span>→</span></Link><span className="notice-dismiss"><X size={16}/></span></div>
    <div className="metrics">{[['Team members','—','Employee records are not enabled',Users],['On leave today','—','Leave management is coming soon',CalendarDays],['Open positions','—','Recruitment is coming soon',Search],['Next payroll','—','Payroll is coming soon',CreditCard]].map(([title,value,note,Icon])=><Metric key={title} title={title} value={value} note={note} icon={Icon}/>)}</div>
    <div className="content-grid"><section className="panel activity-panel"><div className="panel-heading"><div><h2>Workspace activity</h2><p>Recent updates from your organization</p></div></div><div className="empty-chart"><div className="chart-art"><div className="chart-grid"><span/><span/><span/><span/></div><div className="chart-line"/></div><div className="empty-title">Your story starts here</div><p>Activity and trends will appear here<br/>when HR modules are enabled.</p></div></section>
    <section className="panel quick-panel"><div className="panel-heading"><div><h2>Access overview</h2><p>Current organization role and grants</p></div></div><div className="overview-rows"><div className="overview-row"><div className="overview-icon tone-0"><Building2 size={17}/></div><div className="overview-copy"><b>{activeOrganization?.name}</b><span>Selected organization</span></div></div><div className="overview-row"><div className="overview-icon tone-1"><ShieldCheck size={17}/></div><div className="overview-copy"><b>{activeOrganization?.roles?.join(', ')||'Member'}</b><span>Your role</span></div></div><div className="overview-row"><div className="overview-icon tone-2"><Settings size={17}/></div><div className="overview-copy"><b>{activeOrganization?.permissions?.length||0} permissions</b><span>Resolved from your organization roles</span></div></div></div></section></div>
  </div>
}

function Metric({title,value,note,icon:Icon}) { return <div className="metric-card"><div className="metric-head"><span>{title}</span><div className="metric-icon"><Icon size={17}/></div></div><div className="metric-value">{value}</div><div className="metric-note">{note}</div></div> }

function ComingSoon({title}) { return <div className="page module-page"><div className="eyebrow">WORKSPACE MODULE</div><h1>{title}</h1><div className="panel soon-panel"><div className="soon-illustration"><Sparkles size={25}/></div><h2>{title} is coming soon</h2><p>This area will be available as your PeopleOps workspace expands.</p><Link className="primary-button" to="/">Back to dashboard</Link></div></div> }

const loginSchema=z.object({email:z.string().email('Enter a valid email address'),password:z.string().min(1,'Enter your password')})
const registerSchema=z.object({full_name:z.string().min(1,'Enter your name'),email:z.string().email('Enter a valid work email'),password:z.string().min(12,'Use at least 12 characters'),organization_name:z.string().min(2,'Enter an organization name')})

function AuthPage({isRegister=false}) {
  const auth=useAuth();const navigate=useNavigate();const location=useLocation();const [serverError,setServerError]=useState('')
  const schema=isRegister?registerSchema:loginSchema
  const {register,handleSubmit,formState:{errors,isSubmitting}}=useForm({resolver:zodResolver(schema)})
  const submit=async(values)=>{setServerError('');try{if(isRegister) await auth.register(values);else await auth.login(values);navigate(location.state?.from||'/',{replace:true})}catch(error){setServerError(error instanceof ApiError?error.message:error.message||'Unable to connect. Check the API and try again.')}}
  return <div className="auth-screen"><div className="auth-card"><div className="brand auth-brand"><div className="brand-mark"><Building2 size={19}/></div><div><b>people<span>ops</span></b><small>PEOPLE PLATFORM</small></div></div><div className="eyebrow">{isRegister?'GET STARTED':'WELCOME BACK'}</div><h1>{isRegister?'Create your workspace':'Sign in to PeopleOps'}</h1><p className="auth-sub">{isRegister?'A better workday starts with a better people platform.':'Enter your details to access your workspace.'}</p>
    <form onSubmit={handleSubmit(submit)} noValidate>{isRegister&&<FormField label="Your name" name="full_name" register={register} error={errors.full_name} placeholder="Alex Morgan"/>}<FormField label="Work email" name="email" register={register} error={errors.email} placeholder="you@company.com" type="email"/><FormField label="Password" name="password" register={register} error={errors.password} placeholder={isRegister?'At least 12 characters':'Your password'} type="password"/>{isRegister&&<FormField label="Organization name" name="organization_name" register={register} error={errors.organization_name} placeholder="Your company"/>}
      {serverError&&<div className="form-error" role="alert">{serverError}</div>}<button className="primary-button auth-submit" disabled={isSubmitting}>{isSubmitting?'Please wait…':isRegister?'Create workspace':'Sign in'} <span>→</span></button></form>
    <div className="auth-foot">{isRegister?'Already have a workspace?':'New to PeopleOps?'} <Link to={isRegister?'/login':'/register'}>{isRegister?'Sign in':'Create an account'}</Link></div><small className="demo-label">Secure session · Refresh credentials stay in HttpOnly cookies</small></div></div>
}

function FormField({label,name,register,error,placeholder,type='text'}) {return <label>{label}<input {...register(name)} type={type} placeholder={placeholder} aria-invalid={Boolean(error)}/>{error&&<small className="field-error">{error.message}</small>}</label>}

function RoleManager() {
  const [roles,setRoles]=useState([]);const [permissions,setPermissions]=useState([]);const [members,setMembers]=useState([]);const [roleId,setRoleId]=useState('');const [memberId,setMemberId]=useState('');const [selectedPermissionIds,setSelectedPermissionIds]=useState([]);const [selectedRoleIds,setSelectedRoleIds]=useState([]);const [newRole,setNewRole]=useState('');const [loading,setLoading]=useState(true);const [saving,setSaving]=useState(false);const [error,setError]=useState('');const [success,setSuccess]=useState('');const {refreshOrganizations}=useAuth()
  const load=useCallback(async()=>{setLoading(true);setError('');try{const [r,p,m]=await Promise.all([api.request('/roles'),api.request('/permissions'),api.request('/memberships')]);setRoles(r);setPermissions(p);setMembers(m);setRoleId((current)=>r.some((x)=>x.id===current)?current:r[0]?.id||'');setMemberId((current)=>m.some((x)=>x.id===current)?current:m[0]?.id||'')}catch(e){setError(e.message)}finally{setLoading(false)}},[])
  useEffect(()=>{load()},[load])
  useEffect(()=>{const role=roles.find((x)=>x.id===roleId);setSelectedPermissionIds(role?.permission_ids||[])},[roleId,roles])
  useEffect(()=>{const member=members.find((x)=>x.id===memberId);setSelectedRoleIds(member?.role_ids||[])},[memberId,members])
  const selectedRole=roles.find((x)=>x.id===roleId)
  const toggle=(list,setter,id)=>setter(list.includes(id)?list.filter((x)=>x!==id):[...list,id])
  const save=async(fn,message)=>{setSaving(true);setError('');setSuccess('');try{await fn();setSuccess(message);await load();await refreshOrganizations()}catch(e){setError(e.message)}finally{setSaving(false)}}
  const create=async(e)=>{e.preventDefault();if(!newRole.trim())return;await save(async()=>{await api.request('/roles',{method:'POST',body:{name:newRole.trim()}});setNewRole('')},'Role created.')}
  return <div className="page roles-page"><div className="welcome-row"><div><div className="eyebrow">ADMINISTRATION</div><h1>Roles & access</h1><p>Manage organization roles and their server-enforced permissions.</p></div></div>
    {error&&<div className="form-error banner-error" role="alert">{error}</div>}{success&&<div className="success-banner" role="status">{success}</div>}
    {loading?<div className="panel loading-panel">Loading roles and permissions…</div>:<div className="roles-grid">
      <section className="panel role-card"><div className="panel-heading"><div><h2>Organization roles</h2><p>Roles are isolated to this organization.</p></div></div><div className="role-list">{roles.map((role)=><button key={role.id} className={`role-option ${role.id===roleId?'selected':''}`} onClick={()=>setRoleId(role.id)}><span><b>{role.name}</b><small>{role.is_system?'System role':'Custom role'}</small></span><ChevronDown size={15}/></button>)}</div><form className="create-role" onSubmit={create}><label htmlFor="new-role">Create role</label><div><input id="new-role" value={newRole} onChange={(e)=>setNewRole(e.target.value)} maxLength={80} minLength={2} placeholder="e.g. Department Manager"/><button disabled={saving||newRole.trim().length<2}>Add</button></div></form></section>
      <section className="panel permission-card"><div className="panel-heading"><div><h2>Permissions</h2><p>{selectedRole?.name||'Select a role'} · changes apply on the backend</p></div></div><div className="permission-list">{permissions.map((permission)=><label key={permission.id} className="permission-option"><input type="checkbox" checked={selectedPermissionIds.includes(permission.id)} onChange={()=>toggle(selectedPermissionIds,setSelectedPermissionIds,permission.id)} disabled={selectedRole?.is_system}/><span><b>{permission.key}</b><small>{permission.description}</small></span></label>)}</div><div className="card-actions"><button className="primary-button" disabled={saving||!selectedRole||selectedRole.is_system} onClick={()=>save(()=>api.request(`/roles/${roleId}/permissions`,{method:'PUT',body:{permission_ids:selectedPermissionIds}}),'Permissions saved.')}>{saving?'Saving…':'Save permissions'}</button></div>{selectedRole?.is_system&&<p className="muted-note">System owner permissions cannot be edited here.</p>}</section>
      <section className="panel member-role-card"><div className="panel-heading"><div><h2>Member role assignment</h2><p>Assignments only accept roles belonging to this organization.</p></div></div><div className="member-select"><label htmlFor="member-choice">Organization member</label><select id="member-choice" value={memberId} onChange={(e)=>setMemberId(e.target.value)}>{members.map((member)=><option key={member.id} value={member.id}>{member.full_name} · {member.email}</option>)}</select></div><div className="permission-list compact">{roles.map((role)=><label key={role.id} className="permission-option"><input type="checkbox" checked={selectedRoleIds.includes(role.id)} onChange={()=>toggle(selectedRoleIds,setSelectedRoleIds,role.id)}/><span><b>{role.name}</b><small>{role.is_system?'Built-in role':'Custom role'}</small></span></label>)}</div><div className="card-actions"><button className="primary-button" disabled={saving||!memberId} onClick={()=>save(()=>api.request(`/memberships/${memberId}/roles`,{method:'PUT',body:{role_ids:selectedRoleIds}}),'Member roles saved.')}>{saving?'Saving…':'Save member roles'}</button></div></section>
    </div>}
  </div>
}

function initials(name='') { return name.split(/\s+/).filter(Boolean).slice(0,2).map((part)=>part[0]?.toUpperCase()).join('')||'U' }

export default function App() {
  const {loading}=useAuth()
  if(loading)return <div className="full-loading">Restoring your secure session…</div>
  return <Routes><Route path="/login" element={<LoginOnly><AuthPage/></LoginOnly>}/><Route path="/register" element={<LoginOnly><AuthPage isRegister/></LoginOnly>}/><Route path="*" element={<ProtectedApp/>}/></Routes>
}

function LoginOnly({children}) { const {user}=useAuth();return user?<Navigate to="/" replace/>:children }
