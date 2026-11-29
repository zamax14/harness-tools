# Actions, forms, and `use()`

React 19 "Actions" are async functions run inside a transition. React tracks pending state,
errors (to the nearest Error Boundary), optimistic updates, and form reset for you.

## Choosing a form approach

| Form | Use |
|------|-----|
| Simple form, Next.js/RSC framework | `<form action={serverAction}>` + `useActionState` (works before hydration, progressive enhancement) |
| Simple form, SPA | `<form action={clientAction}>` + `useActionState` |
| Complex client form: many fields, field arrays, dependent fields, instant per-field validation | react-hook-form + `zodResolver` |
| Single button mutation with cache invalidation in a TanStack Query app | `useMutation` |

Always re-validate on the server with the same Zod schema; client validation is UX only.

## `useActionState`

```tsx
"use client";
import { useActionState } from "react";
import { createPost, type CreatePostState } from "./actions";

const initial: CreatePostState = { status: "idle" };

export function NewPostForm() {
  const [state, formAction, isPending] = useActionState(createPost, initial);

  return (
    <form action={formAction} noValidate>
      <label htmlFor="title">Title</label>
      <input
        id="title"
        name="title"
        defaultValue={state.status === "error" ? state.values.title : ""}
        aria-invalid={state.status === "error" && !!state.fieldErrors.title}
        aria-describedby="title-error"
      />
      {state.status === "error" && (
        <p id="title-error" role="alert">{state.fieldErrors.title?.[0]}</p>
      )}
      <button type="submit" disabled={isPending}>{isPending ? "Saving..." : "Create"}</button>
    </form>
  );
}
```

```ts
// actions.ts
"use server";
import { z } from "zod";
import { redirect } from "next/navigation";
import { updateTag } from "next/cache";

const CreatePost = z.object({ title: z.string().trim().min(3).max(120) });

export type CreatePostState =
  | { status: "idle" }
  | { status: "error"; fieldErrors: Partial<Record<"title", string[]>>; values: { title: string } };

export async function createPost(_prev: CreatePostState, formData: FormData): Promise<CreatePostState> {
  const user = await requireUser();                 // authN/authZ in EVERY action
  const raw = { title: String(formData.get("title") ?? "") };
  const parsed = CreatePost.safeParse(raw);
  if (!parsed.success) {
    return { status: "error", fieldErrors: z.flattenError(parsed.error).fieldErrors, values: raw };
  }
  const post = await db.post.create({ data: { ...parsed.data, authorId: user.id } });
  updateTag("posts");
  redirect(`/posts/${post.id}`);                    // throws; must be outside try/catch
}
```

Signature: `useActionState(action, initialState, permalink?)` returns
`[state, dispatch, isPending]`. The action receives `(previousState, payload)`. Return
serializable state; return errors as data (expected) and let unexpected errors throw to the
Error Boundary.

Pitfalls:
- Uncontrolled inputs are reset after a successful form action. Return submitted `values` in the
  error state and use `defaultValue` so users don't lose input on validation errors.
- `redirect()`/`notFound()` throw special errors - never wrap them in `try/catch` (or rethrow
  with `unstable_rethrow`).
- Calling `dispatch` outside a form requires `startTransition(() => dispatch(payload))`.

## `useFormStatus`

Reads the status of the parent `<form>` - must be rendered *inside* the form, in a child
component:

```tsx
"use client";
import { useFormStatus } from "react-dom";

export function SubmitButton({ children }: { children: React.ReactNode }) {
  const { pending } = useFormStatus();
  return <button type="submit" disabled={pending} aria-busy={pending}>{children}</button>;
}
```

## `useOptimistic`

```tsx
"use client";
import { useOptimistic, startTransition } from "react";

export function LikeButton({ liked, onToggle }: { liked: boolean; onToggle: (v: boolean) => Promise<void> }) {
  const [optimisticLiked, setOptimisticLiked] = useOptimistic(liked);

  return (
    <button
      aria-pressed={optimisticLiked}
      onClick={() =>
        startTransition(async () => {
          setOptimisticLiked(!optimisticLiked); // shows immediately
          await onToggle(!optimisticLiked);      // on settle, React reverts to the real `liked`
        })
      }
    >
      {optimisticLiked ? "Unlike" : "Like"}
    </button>
  );
}

// List with a reducer
const [optimisticTodos, addOptimistic] = useOptimistic(
  todos,
  (current, newTodo: Todo) => [...current, { ...newTodo, pending: true }],
);
```

The optimistic value only lives while the transition is pending; the source of truth must be
updated (server revalidation, state setter, query invalidation) or it snaps back. On error it
reverts automatically - show the error.

## `useTransition` for non-form async work

```tsx
const [isPending, startTransition] = useTransition();
function onSave() {
  startTransition(async () => {
    const r = await saveDraft(draft);
    if (!r.ok) { setError(r.error); return; }
    startTransition(() => router.push("/drafts")); // state updates after await need their own transition
  });
}
```

## `use()`

Reads a Promise or Context during render. With a Promise, it suspends until resolved (nearest
`<Suspense>` shows fallback; rejection goes to the nearest Error Boundary).

```tsx
// Server Component starts the request, does not await it - streams the rest of the page
export default function Page() {
  const commentsPromise = getComments(); // no await
  return (
    <>
      <Article />
      <Suspense fallback={<CommentsSkeleton />}>
        <Comments commentsPromise={commentsPromise} />
      </Suspense>
    </>
  );
}

// Client Component
"use client";
import { use } from "react";
export function Comments({ commentsPromise }: { commentsPromise: Promise<Comment[]> }) {
  const comments = use(commentsPromise);
  return <ul>{comments.map((c) => <li key={c.id}>{c.body}</li>)}</ul>;
}
```

Rules:
- Never create the Promise inside a Client Component's render (`use(fetch(...))`) - a new
  Promise every render means infinite suspense. Create it in a Server Component, a loader, or
  cache it (TanStack Query `useSuspenseQuery` handles this for you).
- `use(Context)` can be called conditionally, unlike `useContext`.
- `<Context value={...}>` replaces `<Context.Provider value={...}>` in React 19.

## react-hook-form + Zod 4

`@hookform/resolvers` v5 supports Zod 4 via `zodResolver`.

```tsx
"use client";
import { useForm } from "react-hook-form";
import { zodResolver } from "@hookform/resolvers/zod";
import { z } from "zod";

const Signup = z.object({
  email: z.email({ error: "Enter a valid email" }),
  password: z.string().min(12, { error: "At least 12 characters" }),
  plan: z.enum(["free", "pro"]),
});
type SignupInput = z.input<typeof Signup>;
type Signup = z.output<typeof Signup>;

export function SignupForm({ onSubmit }: { onSubmit: (v: Signup) => Promise<void> }) {
  const {
    register,
    handleSubmit,
    setError,
    formState: { errors, isSubmitting },
  } = useForm<SignupInput, unknown, Signup>({
    resolver: zodResolver(Signup),
    defaultValues: { email: "", password: "", plan: "free" },
    mode: "onTouched",
  });

  return (
    <form
      noValidate
      onSubmit={handleSubmit(async (values) => {
        try { await onSubmit(values); }
        catch { setError("root", { message: "Could not sign up. Try again." }); }
      })}
    >
      <label htmlFor="email">Email</label>
      <input id="email" type="email" autoComplete="email" {...register("email")}
        aria-invalid={!!errors.email} aria-describedby={errors.email ? "email-err" : undefined} />
      {errors.email && <p id="email-err" role="alert">{errors.email.message}</p>}

      <label htmlFor="password">Password</label>
      <input id="password" type="password" autoComplete="new-password" {...register("password")}
        aria-invalid={!!errors.password} />
      {errors.password && <p role="alert">{errors.password.message}</p>}

      {errors.root && <p role="alert">{errors.root.message}</p>}
      <button type="submit" disabled={isSubmitting}>Sign up</button>
    </form>
  );
}
```

Tips:
- Always pass `defaultValues` (avoids uncontrolled-to-controlled warnings, enables `reset`).
- Use the three generics `useForm<Input, Context, Output>` when the schema transforms/coerces.
- For third-party controlled inputs use `<Controller>`; for field arrays `useFieldArray` with
  `field.id` as key.
- Avoid `watch()` at the form root (re-renders everything); use `useWatch({ name })` in the
  component that needs it.
- Map server validation errors back with `setError(field, { message })`.

## Native form features to use before JS

- `required`, `type="email"`, `minLength`, `pattern`, `autocomplete`, `inputmode` - free
  validation and mobile keyboards. Add `noValidate` only when you render your own messages.
- `<button type="button">` for non-submit buttons inside forms (default type is `submit`).
- `formAction` on a button to submit the same form to a different action.

## Checklist

- [ ] Server re-validates every action/mutation with a schema and checks authorization.
- [ ] Inputs have labels; errors are linked via `aria-describedby` and announced (`role="alert"`).
- [ ] Pending state disables submit and shows progress.
- [ ] Failed validation preserves user input.
- [ ] `redirect()` not inside `try/catch`.
- [ ] No Promise created in client render passed to `use()`.

Sources:
- https://react.dev/reference/react/useActionState
- https://react.dev/reference/react/useOptimistic
- https://react.dev/reference/react-dom/hooks/useFormStatus
- https://react.dev/reference/react/use
- https://react.dev/reference/react-dom/components/form
- https://react.dev/blog/2024/12/05/react-19
- https://react-hook-form.com/docs/useform
- https://github.com/react-hook-form/resolvers
