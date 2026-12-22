/** Mijoz mini-ilovasi: `/tg` — Telegram bot ichida ochiladi (docs/15).
 *
 * `_layout` dan tashqarida: tizimga kirish yo'q, kimligi Telegram imzolagan
 * `initData` bilan aniqlanadi (`lib/telegram.ts`). Mijoz faqat O'Z buyurtmalarini
 * ko'radi — ro'yxat, bosqichlar bo'yicha bajarilish, to'lov qoldig'i, 3D model.
 *
 * Ochiq buyurtma manzilda (`?o=12`): Telegram'ning «orqaga» tugmasi va telefonning
 * orqaga ishorasi oddiy brauzer tarixi bilan ishlaydi.
 */

import { useQuery } from "@tanstack/react-query"
import { createFileRoute, Link } from "@tanstack/react-router"
import {
  Box,
  Check,
  ChevronRight,
  CircleAlert,
  PackageOpen,
  Phone,
  Send,
} from "lucide-react"
import { useEffect, useState } from "react"
import { TelegramService, type TgOrderCard, type TgOrderDetail } from "@/client"
import { BrandLoader } from "@/components/Common/BrandLoader"
import { Button } from "@/components/ui/button"
import {
  chipColors,
  deadlineTone,
  formatDate,
  groupThousands,
  ORDER_STATUS_COLORS,
  POST_COLORS,
} from "@/lib/mes"
import {
  loadTelegram,
  TG_INIT_DATA,
  type TgWebApp,
  tgClient,
} from "@/lib/telegram"
import { extractErrorMessage } from "@/utils"

export const Route = createFileRoute("/tg")({
  component: TgApp,
  validateSearch: (search: Record<string, unknown>): { o?: number } => {
    const id = Number(search.o)
    return Number.isInteger(id) && id > 0 ? { o: id } : {}
  },
  head: () => ({
    meta: [
      { title: "MebeliX — buyurtmalarim" },
      { name: "robots", content: "noindex, nofollow" },
    ],
  }),
})

/** Jonli ko'rinish: tsexda skan ketayotganda foiz o'zi yangilanadi */
const YANGILASH_MS = 30_000
const YOPIQ = ["delivered", "cancelled"]

/** `18 500 000 so'm` — tiyin faqat bo'lsa. Ofisdagi `formatMoney` doim `,00`
 * ko'rsatadi (hisobot ustunlari uchun); mijozga u ortiqcha shovqin. */
function som(value: string | number | null | undefined): string {
  if (value === null || value === undefined || value === "") return "—"
  const tiyin = Math.round(Number(value) * 100)
  if (!Number.isFinite(tiyin)) return "—"
  const a = Math.abs(tiyin)
  const kasr = a % 100 ? `,${String(a % 100).padStart(2, "0")}` : ""
  return `${tiyin < 0 ? "−" : ""}${groupThousands(String(Math.floor(a / 100)))}${kasr} so'm`
}

function Holat({
  icon,
  title,
  children,
}: {
  icon: React.ReactNode
  title: string
  children?: React.ReactNode
}) {
  return (
    <div className="flex min-h-dvh flex-col items-center justify-center gap-3 bg-surface p-6 text-center">
      {icon}
      <div className="font-semibold text-lg">{title}</div>
      {children}
    </div>
  )
}

function StatusChip({ order }: { order: TgOrderCard }) {
  const color = ORDER_STATUS_COLORS[order.status] ?? "var(--status-draft)"
  return (
    <span
      className="inline-flex shrink-0 items-center gap-1.5 rounded-full px-2.5 py-0.5 font-semibold text-xs"
      style={chipColors(color, 12)}
    >
      <span
        className="size-1.5 rounded-full"
        style={{ backgroundColor: color }}
      />
      {order.status_label}
    </span>
  )
}

function Bar({ percent, color }: { percent: number; color: string }) {
  return (
    <div className="h-2 w-full overflow-hidden rounded-full bg-border/70">
      <div
        className="h-full rounded-full transition-[width] duration-500"
        style={{ width: `${percent}%`, backgroundColor: color }}
      />
    </div>
  )
}

function Bolim({
  title,
  children,
}: {
  title: string
  children: React.ReactNode
}) {
  return (
    <section className="rounded-2xl border border-border bg-card p-4 shadow-sm">
      <h2 className="mb-3 font-semibold text-muted-foreground text-xs uppercase tracking-wide">
        {title}
      </h2>
      {children}
    </section>
  )
}

function Qator({
  label,
  children,
  strong,
}: {
  label: string
  children: React.ReactNode
  strong?: boolean
}) {
  return (
    <div className="flex items-baseline justify-between gap-3 py-1">
      <span className="text-muted-foreground text-sm">{label}</span>
      <span
        className={`text-right tabular-nums ${strong ? "font-semibold text-base" : "text-sm"}`}
      >
        {children}
      </span>
    </div>
  )
}

function Sarlavha({ children }: { children: React.ReactNode }) {
  return (
    <header className="sticky top-0 z-10 flex items-center gap-3 border-border border-b bg-card px-4 py-3">
      <div className="min-w-0 flex-1">{children}</div>
      <img
        src="/assets/logo/logo-navy.png"
        alt="MebeliX"
        className="h-7 w-auto shrink-0"
      />
    </header>
  )
}

function Tasdiqlash({
  tg,
  botUsername,
  kutilmoqda,
  topilmadi,
  onShared,
}: {
  tg: TgWebApp | null
  botUsername: string
  kutilmoqda: boolean
  topilmadi: boolean
  onShared: () => void
}) {
  const botLink = botUsername ? `https://t.me/${botUsername}` : null
  // Eski Telegram (6.9 dan past) kontaktni ilova ichidan so'ray olmaydi — botga yo'naltiramiz
  const soray = tg?.requestContact && tg.isVersionAtLeast?.("6.9")
  return (
    <Holat
      icon={<Phone className="size-10 text-primary" />}
      title="Telefon raqamingizni tasdiqlang"
    >
      <p className="max-w-xs text-muted-foreground text-sm">
        Buyurtmalaringizni ko'rsatish uchun raqamingiz buyurtmadagi raqam bilan
        solishtiriladi.
      </p>
      {kutilmoqda ? (
        <div className="mt-2 text-primary">
          <BrandLoader size={56} />
        </div>
      ) : soray ? (
        <Button
          size="lg"
          className="mt-2"
          onClick={() => tg.requestContact?.((ok) => ok && onShared())}
        >
          <Send /> Raqamni yuborish
        </Button>
      ) : botLink ? (
        <Button
          size="lg"
          className="mt-2"
          onClick={() =>
            tg?.openTelegramLink
              ? tg.openTelegramLink(botLink)
              : window.open(botLink, "_blank")
          }
        >
          <Send /> Botga o'tish
        </Button>
      ) : null}
      {topilmadi && (
        <p className="max-w-xs text-amber-700 text-sm">
          Bu raqam bo'yicha buyurtma topilmadi. Buyurtma boshqa raqamga
          rasmiylashtirilgan bo'lishi mumkin — menejeringizga murojaat qiling.
        </p>
      )}
      {!soray && (
        <p className="max-w-xs text-muted-foreground text-xs">
          Botda /start bosing va «Telefon raqamni yuborish» tugmasini tanlang.
        </p>
      )}
    </Holat>
  )
}

function Royxat({ name }: { name: string }) {
  const orders = useQuery({
    queryKey: ["tg", "orders"],
    queryFn: async () =>
      (await TelegramService.tgOrders({ client: tgClient })).data,
    refetchInterval: YANGILASH_MS,
  })

  return (
    <div className="min-h-dvh bg-surface">
      <Sarlavha>
        <div className="truncate font-semibold leading-tight">
          Buyurtmalarim
        </div>
        <div className="truncate text-muted-foreground text-xs">{name}</div>
      </Sarlavha>

      {orders.isPending ? (
        <div className="flex justify-center p-16 text-primary">
          <BrandLoader size={72} />
        </div>
      ) : orders.isError ? (
        <Xato
          message={extractErrorMessage(orders.error)}
          onRetry={() => orders.refetch()}
        />
      ) : orders.data.length === 0 ? (
        <div className="flex flex-col items-center gap-2 p-16 text-center text-muted-foreground">
          <PackageOpen className="size-10" />
          <p className="text-sm">Sizda hozircha buyurtma yo'q.</p>
        </div>
      ) : (
        <ul className="mx-auto flex max-w-xl flex-col gap-3 p-4">
          {orders.data.map((o) => (
            <li key={o.id}>
              <OrderCard order={o} />
            </li>
          ))}
        </ul>
      )}
    </div>
  )
}

function OrderCard({ order }: { order: TgOrderCard }) {
  const yopiq = YOPIQ.includes(order.status)
  const tone = yopiq ? "" : deadlineTone(order.deadline)
  const qarz = Number(order.debt ?? 0)
  return (
    <Link
      to="/tg"
      search={{ o: order.id }}
      className="block rounded-2xl border border-border bg-card p-4 shadow-sm transition-all active:scale-[0.99]"
    >
      <div className="flex items-start justify-between gap-3">
        <div className="min-w-0">
          <div className="num font-semibold">{order.number}</div>
          {order.name && (
            <div className="truncate text-muted-foreground text-sm">
              {order.name}
            </div>
          )}
        </div>
        <StatusChip order={order} />
      </div>

      {order.status === "production" && order.progress !== null && (
        <div className="mt-3 flex items-center gap-3">
          <Bar percent={order.progress} color="var(--status-production)" />
          <span className="w-10 shrink-0 text-right font-semibold text-sm tabular-nums">
            {order.progress}%
          </span>
        </div>
      )}

      <div className="mt-3 flex items-center justify-between gap-3 text-sm">
        <span
          className={
            tone === "overdue"
              ? "text-red-700"
              : tone === "today"
                ? "text-amber-700"
                : "text-muted-foreground"
          }
        >
          {!yopiq && order.deadline
            ? `Muddat: ${formatDate(order.deadline)}`
            : ""}
        </span>
        <span className="flex items-center gap-1 text-muted-foreground">
          {qarz > 0 && order.status !== "cancelled" && (
            <span className="tabular-nums">Qoldiq: {som(order.debt)}</span>
          )}
          <ChevronRight className="size-4" />
        </span>
      </div>
    </Link>
  )
}

function Xato({ message, onRetry }: { message: string; onRetry: () => void }) {
  return (
    <div className="flex flex-col items-center gap-3 p-12 text-center">
      <CircleAlert className="size-9 text-muted-foreground" />
      <p className="max-w-xs text-muted-foreground text-sm">{message}</p>
      <Button variant="outline" onClick={onRetry}>
        Qayta urinish
      </Button>
    </div>
  )
}

function Kartochka({ id }: { id: number }) {
  const order = useQuery({
    queryKey: ["tg", "order", id],
    queryFn: async () =>
      (
        await TelegramService.tgOrder({
          client: tgClient,
          path: { order_id: id },
        })
      ).data,
    refetchInterval: YANGILASH_MS,
    retry: false,
  })

  if (order.isPending) {
    return (
      <div className="flex min-h-dvh items-center justify-center bg-surface text-primary">
        <BrandLoader size={72} />
      </div>
    )
  }
  if (order.isError) {
    return (
      <div className="min-h-dvh bg-surface">
        <Xato
          message={extractErrorMessage(order.error)}
          onRetry={() => order.refetch()}
        />
        <div className="text-center">
          <Link to="/tg" className="text-primary text-sm underline">
            Buyurtmalar ro'yxati
          </Link>
        </div>
      </div>
    )
  }
  return <Batafsil order={order.data} />
}

function Batafsil({ order }: { order: TgOrderDetail }) {
  const yopiq = YOPIQ.includes(order.status)
  const ishda = order.status === "production" || order.status === "completed"
  const qarz = Number(order.debt ?? 0)
  const xizmatlar = [
    order.packaging && "Qadoqlash",
    order.delivery && "Yetkazib berish",
    order.installation && "O'rnatish",
  ].filter(Boolean) as string[]

  return (
    <div className="min-h-dvh bg-surface pb-6">
      <Sarlavha>
        <div className="num truncate font-semibold leading-tight">
          {order.number}
        </div>
        {order.name && (
          <div className="truncate text-muted-foreground text-xs">
            {order.name}
          </div>
        )}
      </Sarlavha>

      <div className="mx-auto flex max-w-xl flex-col gap-3 p-4">
        <section className="rounded-2xl border border-border bg-card p-4 shadow-sm">
          <div className="flex items-center justify-between gap-3">
            <StatusChip order={order} />
            {!yopiq && order.deadline && (
              <span className="text-muted-foreground text-sm">
                Muddat: {formatDate(order.deadline)}
              </span>
            )}
          </div>
          {ishda && order.progress !== null && (
            <div className="mt-4">
              <div className="mb-1.5 flex items-baseline justify-between">
                <span className="text-muted-foreground text-sm">
                  Umumiy bajarilish
                </span>
                <span className="font-semibold text-2xl tabular-nums">
                  {order.progress}%
                </span>
              </div>
              <Bar
                percent={order.progress}
                color={ORDER_STATUS_COLORS[order.status]}
              />
            </div>
          )}
        </section>

        {ishda && order.stages.length > 0 && (
          <Bolim title="Bosqichlar">
            <ul className="flex flex-col gap-3">
              {order.stages.map((s) => (
                <li key={s.code}>
                  <div className="mb-1 flex items-center justify-between gap-3 text-sm">
                    <span className="flex items-center gap-1.5">
                      {s.done >= s.total && (
                        <Check className="size-4 text-green-700" />
                      )}
                      {s.name}
                    </span>
                    <span className="text-muted-foreground tabular-nums">
                      {s.percent}%
                    </span>
                  </div>
                  <Bar
                    percent={s.percent}
                    color={POST_COLORS[s.code] ?? "var(--primary)"}
                  />
                </li>
              ))}
            </ul>
          </Bolim>
        )}

        {order.products.length > 0 && (
          <Bolim title="Mahsulotlar">
            <ul className="flex flex-col divide-y divide-border">
              {order.products.map((p, i) => (
                <li
                  key={i}
                  className="flex items-baseline justify-between gap-3 py-1.5 text-sm"
                >
                  <span>{p.name}</span>
                  {p.count > 1 && (
                    <span className="shrink-0 text-muted-foreground tabular-nums">
                      × {p.count}
                    </span>
                  )}
                </li>
              ))}
            </ul>
          </Bolim>
        )}

        {order.amount !== null && (
          <Bolim title="To'lov">
            <Qator label="Narxi">{som(order.amount)}</Qator>
            <Qator label="To'langan">{som(order.paid)}</Qator>
            {order.status !== "cancelled" &&
              (qarz > 0 ? (
                <div className="mt-1 border-border border-t pt-1">
                  <Qator label="Qoldiq" strong>
                    {som(order.debt)}
                  </Qator>
                </div>
              ) : (
                <div className="mt-1 flex items-center gap-1.5 border-border border-t pt-2 text-green-700 text-sm">
                  <Check className="size-4" /> To'liq to'langan
                </div>
              ))}
          </Bolim>
        )}

        <Bolim title="Sanalar">
          <Qator label="Qabul qilingan">{formatDate(order.created_at)}</Qator>
          {order.production_started_at && (
            <Qator label="Ishlab chiqarish boshlangan">
              {formatDate(order.production_started_at)}
            </Qator>
          )}
          {order.completed_at && (
            <Qator label="Tayyor bo'lgan">
              {formatDate(order.completed_at)}
            </Qator>
          )}
          {order.delivered_at && (
            <Qator label="Topshirilgan">{formatDate(order.delivered_at)}</Qator>
          )}
          {order.cancelled_at && (
            <Qator label="Bekor qilingan">
              {formatDate(order.cancelled_at)}
            </Qator>
          )}
        </Bolim>

        {xizmatlar.length > 0 && (
          <Bolim title="Xizmatlar">
            <div className="flex flex-wrap gap-2">
              {xizmatlar.map((x) => (
                <span
                  key={x}
                  className="rounded-full bg-surface px-3 py-1 text-sm"
                >
                  {x}
                </span>
              ))}
            </div>
          </Bolim>
        )}

        {order.share_token && (
          <Button asChild size="lg" variant="outline" className="w-full">
            <Link to="/3d/$token" params={{ token: order.share_token }}>
              <Box /> 3D modelni ko'rish
            </Link>
          </Button>
        )}
      </div>
    </div>
  )
}

/** Kontakt yuborilgach bot uni qabul qilib bog'laguncha shuncha kutiladi */
const KUTISH_MS = 15_000

function TgApp() {
  const { o } = Route.useSearch()
  const [tg, setTg] = useState<TgWebApp | null>(null)
  const [kutilmoqda, setKutilmoqda] = useState(false)
  const [topilmadi, setTopilmadi] = useState(false)

  useEffect(() => {
    void loadTelegram().then((app) => {
      if (!app) return
      app.ready()
      app.expand()
      // Sarlavha va fon brend rangida — Telegram qorong'i mavzusida ham sahifa bilan bir butun
      app.setHeaderColor?.("#ffffff")
      app.setBackgroundColor?.("#f4f6f9")
      setTg(app)
    })
  }, [])

  // Telegram'ning «orqaga» tugmasi faqat buyurtma ichida ko'rinadi
  useEffect(() => {
    if (!tg) return
    if (!o) {
      tg.BackButton.hide()
      return
    }
    const orqaga = () => window.history.back()
    tg.BackButton.show()
    tg.BackButton.onClick(orqaga)
    return () => tg.BackButton.offClick(orqaga)
  }, [tg, o])

  const me = useQuery({
    queryKey: ["tg", "me"],
    queryFn: async () =>
      (await TelegramService.tgMe({ client: tgClient })).data,
    enabled: TG_INIT_DATA !== "",
    retry: false,
    // Kontakt yuborildi: bot uni qabul qilguncha so'rab turamiz
    refetchInterval: kutilmoqda ? 1500 : false,
  })

  const linked = me.data?.linked === true
  useEffect(() => {
    if (!kutilmoqda) return
    if (linked) {
      setKutilmoqda(false)
      return
    }
    const t = window.setTimeout(() => {
      setKutilmoqda(false)
      setTopilmadi(true)
    }, KUTISH_MS)
    return () => window.clearTimeout(t)
  }, [kutilmoqda, linked])

  if (TG_INIT_DATA === "") {
    return (
      <Holat
        icon={<Send className="size-10 text-muted-foreground" />}
        title="Telegram orqali oching"
      >
        <p className="max-w-xs text-muted-foreground text-sm">
          Bu sahifa MebeliX botining ichida ishlaydi. Botni oching va
          «Buyurtmalar» tugmasini bosing.
        </p>
      </Holat>
    )
  }
  if (me.isPending) {
    return (
      <div className="flex min-h-dvh items-center justify-center bg-surface text-primary">
        <BrandLoader />
      </div>
    )
  }
  if (me.isError) {
    return (
      <div className="flex min-h-dvh items-center justify-center bg-surface">
        <Xato
          message={extractErrorMessage(me.error)}
          onRetry={() => me.refetch()}
        />
      </div>
    )
  }
  if (!linked) {
    return (
      <Tasdiqlash
        tg={tg}
        botUsername={me.data.bot_username}
        kutilmoqda={kutilmoqda}
        topilmadi={topilmadi}
        onShared={() => {
          setTopilmadi(false)
          setKutilmoqda(true)
        }}
      />
    )
  }
  return o ? <Kartochka id={o} /> : <Royxat name={me.data.full_name} />
}
