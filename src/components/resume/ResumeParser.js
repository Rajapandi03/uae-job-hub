import * as pdfjsLib from 'pdfjs-dist/legacy/build/pdf.mjs'
import mammoth from 'mammoth'
import { extractCandidateSkills, detectCandidateDomain } from '../../matching/skills.js'

// Configure PDF.js worker using Vite's static asset URL (legacy build for broad mobile/desktop support)
if (typeof window !== 'undefined' && !pdfjsLib.GlobalWorkerOptions.workerSrc) {
  pdfjsLib.GlobalWorkerOptions.workerSrc = new URL(
    'pdfjs-dist/legacy/build/pdf.worker.min.mjs',
    import.meta.url
  ).toString()
}

export const LOCAL_STORAGE_KEY = 'hini_resume_v1'

const PDF_LOAD_OPTIONS = {
  cMapUrl: '/pdfjs/cmaps/',
  cMapPacked: true,
  standardFontDataUrl: '/pdfjs/standard_fonts/',
  useSystemFonts: true,
  verbosity: 0,
}

async function extractPdfTextWithDoc(pdf) {
  let fullText = ''
  for (let i = 1; i <= pdf.numPages; i++) {
    const page = await pdf.getPage(i)
    const textContent = await page.getTextContent()
    let pageText = ''
    for (const item of textContent.items || []) {
      const piece = item?.str || ''
      if (piece) {
        pageText += piece + (item.hasEOL ? '\n' : ' ')
      } else if (item?.hasEOL) {
        pageText += '\n'
      }
    }
    fullText += pageText + '\n'
  }
  return fullText
}

async function extractPdfText(arrayBuffer) {
  const bytes = new Uint8Array(arrayBuffer)

  // Quick magic-byte check before invoking PDF.js
  const head = String.fromCharCode(...bytes.slice(0, 16))
  if (!head.includes('%PDF')) {
    throw new Error('This file is not a valid PDF document (missing %PDF header). Try exporting as PDF again or upload DOCX/TXT.')
  }

  let pdf = null
  try {
    // Copy buffer for primary attempt so fallback still owns intact bytes if transferred
    const loadingTask = pdfjsLib.getDocument({ ...PDF_LOAD_OPTIONS, data: bytes.slice() })
    pdf = await loadingTask.promise
    return { text: await extractPdfTextWithDoc(pdf), numPages: pdf.numPages }
  } catch (err) {
    if (err?.name === 'PasswordException') {
      throw new Error('This PDF is password-protected. Please unlock/remove the password and upload again.')
    }
    if (err?.name === 'InvalidPDFException') {
      throw new Error('This PDF file appears corrupted or incomplete. Please re-export it from Word / Google Docs / Canva.')
    }

    // Fallback: inline worker on main thread when Web Worker script loading is blocked by in-app/mobile browsers
    try {
      if (typeof globalThis !== 'undefined' && !globalThis.pdfjsWorker) {
        globalThis.pdfjsWorker = await import('pdfjs-dist/legacy/build/pdf.worker.mjs')
      }
      const fallbackTask = pdfjsLib.getDocument({ ...PDF_LOAD_OPTIONS, data: bytes.slice() })
      pdf = await fallbackTask.promise
      return { text: await extractPdfTextWithDoc(pdf), numPages: pdf.numPages }
    } catch (fallbackErr) {
      if (fallbackErr?.name === 'PasswordException') {
        throw new Error('This PDF is password-protected. Please unlock/remove the password and upload again.')
      }
      console.error('PDF Parsing error (primary + fallback):', err, fallbackErr)
      throw new Error(
        'Failed to read this PDF file. Please ensure it is an unlocked text-based PDF, or upload a .docx / .txt version.'
      )
    }
  }
}

function detectFileKind(file) {
  const fileName = file?.name || 'resume'
  const ext = fileName.includes('.') ? fileName.split('.').pop().toLowerCase() : ''
  const mime = (file?.type || '').toLowerCase()

  if (ext === 'pdf' || mime === 'application/pdf') return 'pdf'
  if (ext === 'docx' || mime.includes('wordprocessingml')) return 'docx'
  if (ext === 'doc' || mime === 'application/msword') return 'doc'
  if (ext === 'txt' || mime.startsWith('text/')) return 'txt'
  return ext || 'unknown'
}

/**
 * Parse uploaded resume file (PDF, DOCX, or TXT).
 * Supports broad browser compatibility, font/cMap handling, NFKC ligatures,
 * and automatic worker fallback.
 */
export async function parseResumeFile(file) {
  if (!file) throw new Error('No file provided')
  if (typeof file.size === 'number' && file.size === 0) {
    throw new Error('Uploaded file is empty (0 bytes). Please select a valid resume file.')
  }

  const fileName = file.name || 'resume'
  const kind = detectFileKind(file)
  let rawText = ''
  let pdfPages = 0

  if (kind === 'pdf') {
    const arrayBuffer = await file.arrayBuffer()
    const parsedPdf = await extractPdfText(arrayBuffer)
    rawText = parsedPdf.text || ''
    pdfPages = parsedPdf.numPages || 0
  } else if (kind === 'docx') {
    try {
      const arrayBuffer = await file.arrayBuffer()
      const result = await mammoth.extractRawText({ arrayBuffer })
      rawText = result.value || ''
    } catch (err) {
      console.error('DOCX Parsing error:', err)
      throw new Error('Failed to parse DOCX file. Please ensure it is a valid Word (.docx) document.')
    }
  } else if (kind === 'doc') {
    throw new Error('Legacy binary .doc files are not supported in the browser. Please Save As .pdf or .docx.')
  } else if (kind === 'txt') {
    try {
      rawText = await file.text()
    } catch (err) {
      console.error('TXT Parsing error:', err)
      throw new Error('Failed to read text file.')
    }
  } else {
    throw new Error('Unsupported file format. Please upload a .pdf, .docx, or .txt file.')
  }

  // Normalize ligatures (fi, fl), smart quotes, and dashes before stripping non-ASCII control chars
  const normalizedText = rawText.normalize('NFKC')
  let cleanedText = normalizedText
    .replace(/[^\x20-\x7E\n\r\t]/g, ' ')
    .replace(/[ \t]{2,}/g, ' ')
    .trim()

  if (cleanedText.startsWith('%PDF') || cleanedText.substring(0, 100).includes('%PDF-')) {
    throw new Error('File contains unparsed PDF binary stream. Please upload a text-readable PDF.')
  }

  let words = cleanedText.split(/\s+/).filter(Boolean)
  if (words.length < 10) {
    if (kind === 'pdf' && pdfPages > 0) {
      throw new Error(
        'This PDF appears to be a scanned image without selectable text. Please export a text-based PDF (from Word / Google Docs / Canva) or upload a .docx or .txt CV.'
      )
    }
    throw new Error('Could not extract readable text from document. Please ensure your resume is text-selectable.')
  }

  // Trim overly long resumes gracefully instead of failing upload
  if (words.length > 8000) {
    words = words.slice(0, 8000)
    cleanedText = words.join(' ')
  }
  const wordCount = words.length

  // Detect candidate domain & extract domain-aligned skills
  const detectedDomain = detectCandidateDomain([], cleanedText, fileName)
  const skills = extractCandidateSkills(cleanedText, detectedDomain)

  const resumeData = {
    fileName,
    text: cleanedText,
    skills,
    detectedDomain,
    wordCount,
    uploadedAt: new Date().toISOString()
  }

  // Save to localStorage under key: hini_resume_v1 (trim text if storage quota tight)
  try {
    localStorage.setItem(LOCAL_STORAGE_KEY, JSON.stringify(resumeData))
  } catch (err) {
    try {
      const compact = { ...resumeData, text: cleanedText.slice(0, 20000) }
      localStorage.setItem(LOCAL_STORAGE_KEY, JSON.stringify(compact))
    } catch (err2) {
      console.warn('LocalStorage save failed:', err2)
    }
  }

  return resumeData
}

/**
 * Load saved resume from localStorage
 */
export function getSavedResume() {
  try {
    const item = localStorage.getItem(LOCAL_STORAGE_KEY)
    if (!item) return null
    const parsed = JSON.parse(item)
    if (parsed && parsed.text) {
      const detectedDomain = detectCandidateDomain([], parsed.text, parsed.fileName || '')
      parsed.detectedDomain = detectedDomain
      parsed.skills = extractCandidateSkills(parsed.text, detectedDomain)
    }
    return parsed
  } catch {
    return null
  }
}

/**
 * Save updated resume state to localStorage
 */
export function saveResumeState(resumeData) {
  try {
    if (!resumeData) {
      localStorage.removeItem(LOCAL_STORAGE_KEY)
    } else {
      localStorage.setItem(LOCAL_STORAGE_KEY, JSON.stringify(resumeData))
    }
  } catch (err) {
    console.warn('LocalStorage save failed:', err)
  }
}

/**
 * Remove saved resume
 */
export function clearSavedResume() {
  try {
    localStorage.removeItem(LOCAL_STORAGE_KEY)
  } catch (err) {
    console.warn('LocalStorage clear failed:', err)
  }
}
