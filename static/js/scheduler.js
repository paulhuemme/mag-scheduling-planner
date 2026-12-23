function getCookie(name) {
    let cookieValue = null;
    if (document.cookie && document.cookie !== '') {
        const cookies = document.cookie.split(';');
        for (let i = 0; i < cookies.length; i++) {
            const cookie = cookies[i].trim();
            if (cookie.substring(0, name.length + 1) === (name + '=')) {
                cookieValue = decodeURIComponent(cookie.substring(name.length + 1));
                break;
            }
        }
    }
    return cookieValue;
}

function initTimeHackClocks() {
    const clocks = document.querySelectorAll('[data-time-hack-clock]');
    if (!clocks.length || !window.Intl || !Intl.DateTimeFormat) {
        return;
    }
    if (window.schedulerTimeHackClockStarted) {
        return;
    }
    window.schedulerTimeHackClockStarted = true;

    const tokyoFormatter = new Intl.DateTimeFormat('en-US', {
        timeZone: 'Asia/Tokyo',
        hour: '2-digit',
        minute: '2-digit',
        second: '2-digit',
        hour12: false,
    });
    const zuluFormatter = new Intl.DateTimeFormat('en-US', {
        timeZone: 'UTC',
        hour: '2-digit',
        minute: '2-digit',
        second: '2-digit',
        hour12: false,
    });

    function getTimeParts(formatter) {
        const values = {};
        formatter.formatToParts(new Date()).forEach(function (part) {
            values[part.type] = part.value;
        });
        return {
            hour: Number(values.hour || 0) % 24,
            minute: Number(values.minute || 0),
            second: Number(values.second || 0),
        };
    }

    function padClockValue(value) {
        return String(value).padStart(2, '0');
    }

    function formatClockLabel(formatter, suffix) {
        const time = getTimeParts(formatter);
        return padClockValue(time.hour) + ':' + padClockValue(time.minute) + ':' + padClockValue(time.second) + ' ' + suffix;
    }

    function updateClock(clock) {
        const time = getTimeParts(tokyoFormatter);
        const hourHand = clock.querySelector('[data-clock-hour-hand], .pilot-clock-hour-hand');
        const minuteHand = clock.querySelector('[data-clock-minute-hand], .pilot-clock-minute-hand');
        const secondHand = clock.querySelector('[data-clock-second-hand], .pilot-clock-second-hand');
        const digitalClock = clock.querySelector('[data-clock-digital]');
        const zuluClock = clock.querySelector('[data-clock-zulu]');
        const hourDegrees = ((time.hour % 12) + (time.minute / 60) + (time.second / 3600)) * 30;
        const minuteDegrees = (time.minute + (time.second / 60)) * 6;
        const secondDegrees = time.second * 6;

        if (hourHand) {
            hourHand.style.transform = 'translateX(-50%) rotate(' + hourDegrees + 'deg)';
        }
        if (minuteHand) {
            minuteHand.style.transform = 'translateX(-50%) rotate(' + minuteDegrees + 'deg)';
        }
        if (secondHand) {
            secondHand.style.transform = 'translateX(-50%) rotate(' + secondDegrees + 'deg)';
        }
        if (digitalClock) {
            digitalClock.textContent = formatClockLabel(tokyoFormatter, 'JST');
        }
        if (zuluClock) {
            zuluClock.textContent = formatClockLabel(zuluFormatter, 'Zulu');
        }
    }

    function updateClocks() {
        document.querySelectorAll('[data-time-hack-clock]').forEach(updateClock);
    }

    updateClocks();
    window.setInterval(updateClocks, 1000);
}

if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', initTimeHackClocks);
} else {
    initTimeHackClocks();
}
