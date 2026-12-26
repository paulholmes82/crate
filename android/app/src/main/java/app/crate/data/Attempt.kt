package app.crate.data

import kotlinx.coroutines.CancellationException

/**
 * runCatching for calls that suspend. Being cancelled (the screen closed, or a newer search replaced this one) isn't
 * a failure: it's passed on, so nobody is told "StandaloneCoroutine was cancelled".
 */
inline fun <T> attempt(block: () -> T): Result<T> = try {
    Result.success(block())
} catch (e: CancellationException) {
    throw e
} catch (e: Exception) {
    Result.failure(e)
}
