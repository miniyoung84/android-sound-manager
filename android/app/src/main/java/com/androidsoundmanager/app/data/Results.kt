package com.androidsoundmanager.app.data

import kotlin.coroutines.cancellation.CancellationException

/**
 * Like [runCatching], but lets a coroutine's cancellation through instead of turning it into a
 * failure, so cancelled work stops instead of carrying on (or reporting an error).
 */
inline fun <T> runCatchingCancellable(block: () -> T): Result<T> =
    try {
        Result.success(block())
    } catch (e: CancellationException) {
        throw e
    } catch (e: Throwable) {
        Result.failure(e)
    }
