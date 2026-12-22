/** Telegram mini-ilovasi bilan bog'lanish (docs/15).
 *
 * Telegram sahifani `…/tg#tgWebAppData=<initData>&tgWebAppVersion=…` ko'rinishida
 * ochadi. `initData` — bot tokeni bilan imzolangan «kim ochdi» ma'lumoti; backend
 * har so'rovda imzoni tekshiradi (`Authorization: tma <initData>`), ya'ni mini-ilova
 * MES sessiyasidan (cookie) umuman foydalanmaydi.
 *
 * Bu modul `main.tsx` dan, router yaratilishidan OLDIN yuklanadi: marshrut fayli
 * dangasa yuklanadi va u ishga tushguncha router manzilni qayta yozib, hash'ni
 * o'zgartirib qo'yishi mumkin. Shuning uchun hash shu yerda, eng boshida o'qiladi.
 */

import { createClient, createConfig } from "@/client/client"
import { API_BASE } from "@/utils"

const KEY = "mx-tg-init-data"

function capture(): string {
  try {
    const params = new URLSearchParams(window.location.hash.replace(/^#/, ""))
    const raw = params.get("tgWebAppData")
    if (raw) {
      // Sahifa ilova ichida yangilansa hash yo'q bo'ladi — tab yopilguncha saqlanadi
      sessionStorage.setItem(KEY, raw)
      // Telegram skripti keyinroq (asinxron) yuklanadi va ochilish parametrlarini
      // (versiya, platforma) hash'dan o'qiydi; topmasa o'zining shu kalitidan
      // tiklaydi. Versiyasiz u `requestContact` ni «qo'llanmaydi» deb rad etadi.
      sessionStorage.setItem(
        "__telegram__initParams",
        JSON.stringify(Object.fromEntries(params)),
      )
      return raw
    }
    return sessionStorage.getItem(KEY) ?? ""
  } catch {
    return "" // sessionStorage yopiq (maxfiy rejim) — ilova «Telegram orqali oching» deydi
  }
}

/** Bo'sh — sahifa Telegram'dan tashqarida ochilgan. */
export const TG_INIT_DATA: string = capture()

/** Mini-ilovaning O'Z klienti. Umumiy `client` dan ataylab alohida: unda cookie
 * (`withCredentials`) va 401 da sessiyani yangilaydigan interceptor bor — ikkalasi
 * ham xodimlar uchun. Bu yerda 401 «initData eskirdi» degani, yangilab bo'lmaydi. */
export const tgClient = createClient(
  createConfig({
    baseURL: API_BASE,
    throwOnError: true,
    timeout: Number(import.meta.env.VITE_API_TIMEOUT_MS ?? 30_000),
    headers: { Authorization: `tma ${TG_INIT_DATA}` },
  }),
)

/** Telegram WebApp obyektining biz ishlatadigan qismi. */
export type TgWebApp = {
  ready: () => void
  expand: () => void
  BackButton: {
    show: () => void
    hide: () => void
    onClick: (cb: () => void) => void
    offClick: (cb: () => void) => void
  }
  /** Bot API 6.9+: foydalanuvchi rozi bo'lsa kontakti BOTGA xabar bo'lib boradi */
  requestContact?: (cb: (shared: boolean) => void) => void
  openTelegramLink?: (url: string) => void
  setHeaderColor?: (color: string) => void
  setBackgroundColor?: (color: string) => void
  isVersionAtLeast?: (version: string) => boolean
}

declare global {
  interface Window {
    Telegram?: { WebApp?: TgWebApp }
  }
}

let sdk: Promise<TgWebApp | null> | null = null

/** Telegram skriptini FAQAT mini-ilova sahifasi yuklaydi: `index.html` ga qo'yilsa
 * tsex terminali ham har ochilishda tashqi saytga murojaat qilardi. Yuklanmasa
 * `null` — ilova baribir ishlaydi (faqat «orqaga» tugmasi va kontakt so'rovi yo'q). */
export function loadTelegram(): Promise<TgWebApp | null> {
  sdk ??= new Promise((resolve) => {
    if (window.Telegram?.WebApp) {
      resolve(window.Telegram.WebApp)
      return
    }
    const script = document.createElement("script")
    script.src = "https://telegram.org/js/telegram-web-app.js"
    script.async = true
    script.onload = () => resolve(window.Telegram?.WebApp ?? null)
    script.onerror = () => resolve(null)
    document.head.appendChild(script)
  })
  return sdk
}
