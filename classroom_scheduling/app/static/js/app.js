document.addEventListener("DOMContentLoaded", () => {
  // 1. Mobile Navigation Toggle
  const navToggle = document.getElementById("navToggle");
  const navLinks = document.getElementById("navLinks");
  if (navToggle && navLinks) {
    navToggle.addEventListener("click", () => {
      navLinks.classList.toggle("open");
    });
  }

  // 2. Profile Popup Dropdown Toggle
  const profileDropdown = document.getElementById("profileDropdown");
  const profileTrigger = document.getElementById("profileDropdownTrigger");
  const profilePopup = document.getElementById("profilePopupMenu");

  if (profileDropdown && profileTrigger && profilePopup) {
    profileTrigger.addEventListener("click", (e) => {
      e.stopPropagation();
      const isOpen = profileDropdown.classList.toggle("open");
      profileTrigger.setAttribute("aria-expanded", String(isOpen));
    });

    document.addEventListener("click", (e) => {
      if (!profileDropdown.contains(e.target)) {
        profileDropdown.classList.remove("open");
        profileTrigger.setAttribute("aria-expanded", "false");
      }
    });

    document.addEventListener("keydown", (e) => {
      if (e.key === "Escape") {
        profileDropdown.classList.remove("open");
        profileTrigger.setAttribute("aria-expanded", "false");
      }
    });
  }

  // 3. Password Match Validation (Account Request & Change Password)
  function bindPasswordMatcher(pwId, confirmId, msgId) {
    const pw = document.getElementById(pwId);
    const confirm = document.getElementById(confirmId);
    const msg = document.getElementById(msgId);
    if (!pw || !confirm || !msg) return;

    const checkMatch = () => {
      if (!confirm.value) {
        msg.textContent = "";
        return;
      }
      if (pw.value === confirm.value) {
        msg.textContent = "Passwords match.";
        msg.style.color = "#15803d";
      } else {
        msg.textContent = "Passwords do not match.";
        msg.style.color = "#b91c1c";
      }
    };

    pw.addEventListener("input", checkMatch);
    confirm.addEventListener("input", checkMatch);
  }

  bindPasswordMatcher("new_password", "confirm_new_password", "profilePwMatchMsg");
  bindPasswordMatcher("password", "confirm_password", "pwMatchMsg");

  // 4. Subject Code Auto-Formatter ("IT- 213", "IT -213", "IT-213", "it 213" -> "IT - 213")
  function formatSubjectCode(raw) {
    if (!raw) return "";
    let cleaned = raw.replace(/[<>"';]/g, "").trim().replace(/\s+/g, " ").toUpperCase();
    if (cleaned.includes("-")) {
      cleaned = cleaned.replace(/^([A-Z0-9]+)\s*-\s*(.+)$/, "$1 - $2");
    } else {
      cleaned = cleaned.replace(/^([A-Z]{2,10})\s*(\d+[A-Z0-9]*)$/, "$1 - $2");
    }
    return cleaned;
  }

  const subjectInput = document.getElementById("subject_code");
  const reserveForm = document.getElementById("instructorReserveForm");
  if (subjectInput) {
    subjectInput.addEventListener("blur", () => {
      subjectInput.value = formatSubjectCode(subjectInput.value);
    });
  }
  if (reserveForm && subjectInput) {
    reserveForm.addEventListener("submit", () => {
      subjectInput.value = formatSubjectCode(subjectInput.value);
    });
  }

  // 5. Authoritative Philippine Time Helper (API + Fallback)
  let serverClockAnchor = null;

  function getBrowserManilaNow() {
    const now = new Date();
    const parts = new Intl.DateTimeFormat("en-CA", {
      timeZone: "Asia/Manila",
      year: "numeric",
      month: "2-digit",
      day: "2-digit",
      hour: "2-digit",
      minute: "2-digit",
      hourCycle: "h23",
    }).formatToParts(now);

    const map = {};
    parts.forEach((p) => {
      map[p.type] = p.value;
    });

    return {
      date: `${map.year}-${map.month}-${map.day}`,
      hour: parseInt(map.hour, 10),
      minute: parseInt(map.minute, 10),
    };
  }

  function syncServerClock(serverNowObj) {
    if (serverNowObj && serverNowObj.date && typeof serverNowObj.hour === "number") {
      serverClockAnchor = {
        date: serverNowObj.date,
        hour: serverNowObj.hour,
        minute: serverNowObj.minute || 0,
        syncedAtMs: Date.now(),
      };
    }
  }

  function getEffectiveNow() {
    if (!serverClockAnchor) {
      return getBrowserManilaNow();
    }
    const elapsedMins = Math.floor((Date.now() - serverClockAnchor.syncedAtMs) / 60000);
    if (elapsedMins <= 0) {
      return {
        date: serverClockAnchor.date,
        hour: serverClockAnchor.hour,
        minute: serverClockAnchor.minute,
      };
    }
    const [y, m, d] = serverClockAnchor.date.split("-").map(Number);
    const dt = new Date(Date.UTC(y, m - 1, d, serverClockAnchor.hour, serverClockAnchor.minute + elapsedMins));
    const yyyy = dt.getUTCFullYear();
    const mm = String(dt.getUTCMonth() + 1).padStart(2, "0");
    const dd = String(dt.getUTCDate()).padStart(2, "0");
    return {
      date: `${yyyy}-${mm}-${dd}`,
      hour: dt.getUTCHours(),
      minute: dt.getUTCMinutes(),
    };
  }

  function isTimeSlotPassed(targetDateStr, startTimeStr) {
    const now = getEffectiveNow();
    if (targetDateStr < now.date) return true;
    if (targetDateStr > now.date) return false;

    const [slotHour, slotMinute] = startTimeStr.split(":").map(Number);
    const slotTotalMins = slotHour * 60 + (slotMinute || 0);
    const nowTotalMins = now.hour * 60 + now.minute;
    return slotTotalMins <= nowTotalMins;
  }

  function formatHourLabel(hour24) {
    const period = hour24 >= 12 ? "PM" : "AM";
    const h12 = hour24 % 12 === 0 ? 12 : hour24 % 12;
    return `${h12}:00 ${period}`;
  }

  // 6. Interactive Monthly Calendar & Room Availability Modal
  const calendarGrid = document.getElementById("calendarGrid");
  if (!calendarGrid) return;

  const mode = calendarGrid.dataset.mode || "public";
  const canReserve = calendarGrid.dataset.canReserve !== "false";
  const isAdmin = calendarGrid.dataset.isAdmin === "true";
  let currentYear = parseInt(calendarGrid.dataset.year, 10);
  let currentMonth = parseInt(calendarGrid.dataset.month, 10);
  let bookedDates = new Set();

  try {
    const parsedBooked = JSON.parse(calendarGrid.dataset.booked || "[]");
    bookedDates = new Set(parsedBooked);
  } catch (_) {
    bookedDates = new Set();
  }

  try {
    const initialServerNow = JSON.parse(calendarGrid.dataset.serverNow || "{}");
    syncServerClock(initialServerNow);
  } catch (_) {}

  fetch("/api/time/now")
    .then((res) => (res.ok ? res.json() : null))
    .then((data) => {
      if (data) {
        syncServerClock(data);
        renderCalendar();
      }
    })
    .catch(() => {});

  const monthLabel = document.getElementById("calendarMonthLabel");
  const prevMonthBtn = document.getElementById("prevMonthBtn");
  const nextMonthBtn = document.getElementById("nextMonthBtn");
  const todayBtn = document.getElementById("todayBtn");

  const modalBackdrop = document.getElementById("dayScheduleModal");
  const modalDateHeading = document.getElementById("modalDateHeading");
  const closeModalBtn = document.getElementById("closeModalBtn");
  const roomAccordionContainer = document.getElementById("roomAccordionContainer");

  const bookingDrawer = document.getElementById("instructorBookingDrawer");
  const bookingDrawerTitle = document.getElementById("bookingDrawerTitle");
  const cancelBookingDrawerBtn = document.getElementById("cancelBookingDrawerBtn");
  const bookClassroomId = document.getElementById("bookClassroomId");
  const bookReservationDate = document.getElementById("bookReservationDate");
  const bookStartTime = document.getElementById("bookStartTime");
  const bookEndTime = document.getElementById("bookEndTime");

  let activeModalDate = null;
  let activeModalRooms = [];

  const MONTH_NAMES = [
    "January", "February", "March", "April", "May", "June",
    "July", "August", "September", "October", "November", "December",
  ];

  function renderCalendar() {
    const effectiveTodayStr = getEffectiveNow().date;
    if (monthLabel) {
      monthLabel.textContent = `${MONTH_NAMES[currentMonth - 1]} ${currentYear}`;
    }

    const firstWeekday = new Date(currentYear, currentMonth - 1, 1).getDay();
    const daysInMonth = new Date(currentYear, currentMonth, 0).getDate();

    calendarGrid.innerHTML = "";

    for (let i = 0; i < firstWeekday; i++) {
      const emptyCell = document.createElement("div");
      emptyCell.className = "calendar-day empty";
      calendarGrid.appendChild(emptyCell);
    }

    for (let day = 1; day <= daysInMonth; day++) {
      const mm = String(currentMonth).padStart(2, "0");
      const dd = String(day).padStart(2, "0");
      const isoDate = `${currentYear}-${mm}-${dd}`;
      const isToday = isoDate === effectiveTodayStr;

      const cell = document.createElement("button");
      cell.type = "button";
      cell.className = "calendar-day" + (isToday ? " today" : "");
      cell.style.cssText =
        "display:flex;flex-direction:column;justify-content:space-between;align-items:flex-start;min-height:84px;padding:0.55rem 0.65rem;text-align:left;cursor:pointer;";

      const numSpan = document.createElement("span");
      numSpan.className = "calendar-day-num";
      numSpan.textContent = String(day);
      if (isToday) {
        numSpan.style.cssText =
          "width:28px;height:28px;border-radius:50%;background:var(--maroon,#7b1113);color:#ffffff;display:inline-flex;align-items:center;justify-content:center;font-weight:700;font-size:0.9rem;";
      } else {
        numSpan.style.cssText = "color:#1f2937;font-weight:700;font-size:0.95rem;";
      }
      cell.appendChild(numSpan);

      if (bookedDates.has(isoDate)) {
        const badge = document.createElement("span");
        badge.className = "booked-pill";
        badge.textContent = "Scheduled";
        badge.style.cssText =
          "align-self:center;background:#dcfce7;color:#15803d;font-size:0.72rem;font-weight:700;padding:0.18rem 0.65rem;border-radius:999px;";
        cell.appendChild(badge);
      }

      cell.addEventListener("click", () => openDateModal(isoDate));
      calendarGrid.appendChild(cell);
    }
  }

  async function fetchBookedDatesForMonth(year, month) {
    try {
      const res = await fetch(`/api/schedules/booked-dates?year=${year}&month=${month}`);
      if (!res.ok) return;
      const data = await res.json();
      bookedDates = new Set(data.booked_dates || []);
    } catch (_) {}
  }

  if (prevMonthBtn) {
    prevMonthBtn.addEventListener("click", async () => {
      currentMonth -= 1;
      if (currentMonth < 1) {
        currentMonth = 12;
        currentYear -= 1;
      }
      await fetchBookedDatesForMonth(currentYear, currentMonth);
      renderCalendar();
    });
  }

  if (nextMonthBtn) {
    nextMonthBtn.addEventListener("click", async () => {
      currentMonth += 1;
      if (currentMonth > 12) {
        currentMonth = 1;
        currentYear += 1;
      }
      await fetchBookedDatesForMonth(currentYear, currentMonth);
      renderCalendar();
    });
  }

  if (todayBtn) {
    todayBtn.addEventListener("click", async () => {
      const [y, m] = getEffectiveNow().date.split("-").map(Number);
      currentYear = y;
      currentMonth = m;
      await fetchBookedDatesForMonth(currentYear, currentMonth);
      renderCalendar();
    });
  }

  function closeModal() {
    if (!modalBackdrop) return;
    modalBackdrop.classList.remove("open");
    modalBackdrop.setAttribute("aria-hidden", "true");
    activeModalDate = null;
    if (bookingDrawer) {
      bookingDrawer.style.display = "none";
    }
  }

  if (closeModalBtn) {
    closeModalBtn.addEventListener("click", closeModal);
  }
  if (modalBackdrop) {
    modalBackdrop.addEventListener("click", (e) => {
      if (e.target === modalBackdrop) closeModal();
    });
  }
  if (cancelBookingDrawerBtn && bookingDrawer) {
    cancelBookingDrawerBtn.addEventListener("click", () => {
      bookingDrawer.style.display = "none";
    });
  }

  function populateEndTimesForRoom(room, targetDateStr, selectedStartStr) {
    if (!bookEndTime) return;
    const startHour = parseInt(selectedStartStr.split(":")[0], 10);
    bookEndTime.innerHTML = "";

    for (let h = startHour; h < 21; h++) {
      const slot = room.slots.find((s) => parseInt(s.start_time.split(":")[0], 10) === h);
      const passed = !slot || slot.is_passed || isTimeSlotPassed(targetDateStr, slot.start_time);
      if (!slot || !slot.is_available || passed) break;

      const endHour = h + 1;
      const endVal = `${String(endHour).padStart(2, "0")}:00`;
      const opt = document.createElement("option");
      opt.value = endVal;
      opt.textContent = formatHourLabel(endHour);
      bookEndTime.appendChild(opt);
    }

    if (bookingDrawerTitle) {
      const endVal = bookEndTime.value || `${String(startHour + 1).padStart(2, "0")}:00`;
      const endHour = parseInt(endVal.split(":")[0], 10);
      bookingDrawerTitle.innerHTML = `<iconify-icon icon="mdi:bookmark-plus"></iconify-icon> Request ${room.room_name} (${formatHourLabel(startHour)} – ${formatHourLabel(endHour)})`;
    }
  }

  function openBookingDrawer(room, targetDateStr, clickedStartTimeStr) {
    if (!canReserve) return;
    if (!bookingDrawer || !bookClassroomId || !bookReservationDate || !bookStartTime) return;
    const clickedSlot = room.slots.find((s) => s.start_time === clickedStartTimeStr);
    if (!clickedSlot || !clickedSlot.is_available || isTimeSlotPassed(targetDateStr, clickedStartTimeStr)) {
      return;
    }

    bookClassroomId.value = String(room.id);
    bookReservationDate.value = targetDateStr;
    bookStartTime.innerHTML = "";

    room.slots.forEach((slot) => {
      const passed = slot.is_passed || isTimeSlotPassed(targetDateStr, slot.start_time);
      if (slot.is_available && !passed) {
        const opt = document.createElement("option");
        opt.value = slot.start_time;
        const h = parseInt(slot.start_time.split(":")[0], 10);
        opt.textContent = formatHourLabel(h);
        if (slot.start_time === clickedStartTimeStr) {
          opt.selected = true;
        }
        bookStartTime.appendChild(opt);
      }
    });

    populateEndTimesForRoom(room, targetDateStr, clickedStartTimeStr);

    bookStartTime.onchange = () => {
      populateEndTimesForRoom(room, targetDateStr, bookStartTime.value);
    };
    if (bookEndTime) {
      bookEndTime.onchange = () => {
        const sH = parseInt(bookStartTime.value.split(":")[0], 10);
        const eH = parseInt(bookEndTime.value.split(":")[0], 10);
        if (bookingDrawerTitle) {
          bookingDrawerTitle.innerHTML = `<iconify-icon icon="mdi:bookmark-plus"></iconify-icon> Request ${room.room_name} (${formatHourLabel(sH)} – ${formatHourLabel(eH)})`;
        }
      };
    }

    bookingDrawer.style.display = "block";
    bookingDrawer.scrollIntoView({ behavior: "smooth", block: "nearest" });
  }

  function createRoomAccordionHeader(roomName, badgeText, badgeStyle, isOpen) {
    const headerBtn = document.createElement("button");
    headerBtn.type = "button";
    headerBtn.className = "room-accordion-trigger";
    headerBtn.style.cssText =
      "width:100%;background:var(--maroon,#7b1113);color:#ffffff;border:none;padding:0.85rem 1.15rem;display:flex;align-items:center;justify-content:space-between;cursor:pointer;font-size:1rem;font-weight:700;text-align:left;";

    headerBtn.innerHTML = `
      <span style="display:flex;align-items:center;gap:0.55rem;color:#ffffff;">
        <iconify-icon icon="mdi:door" width="20"></iconify-icon>
        <span>${roomName}</span>
      </span>
      <span style="display:flex;align-items:center;gap:0.65rem;">
        <span style="${badgeStyle}">${badgeText}</span>
        <iconify-icon icon="mdi:chevron-down" width="20" class="accordion-chevron" style="transition:transform 0.2s;transform:${isOpen ? "rotate(180deg)" : "rotate(0deg)"};"></iconify-icon>
      </span>
    `;
    return headerBtn;
  }

  function renderInstructorRooms(rooms, targetDateStr) {
    if (!roomAccordionContainer) return;
    roomAccordionContainer.innerHTML = "";

    rooms.forEach((room) => {
      const isOpen = false;
      const validOpenCount = room.slots.filter(
        (s) => s.is_available && !(s.is_passed || isTimeSlotPassed(targetDateStr, s.start_time))
      ).length;

      const item = document.createElement("div");
      item.className = "room-accordion-item" + (isOpen ? " open" : "");
      item.style.cssText =
        "border:1px solid #e5e7eb;border-radius:10px;overflow:hidden;margin-bottom:0.75rem;background:#ffffff;";

      const pillStyle =
        "background:rgba(255,255,255,0.18);color:#ffffff;padding:0.24rem 0.75rem;border-radius:999px;font-size:0.78rem;font-weight:700;";
      const headerBtn = createRoomAccordionHeader(
        room.room_name,
        `${validOpenCount}/14 Hrs Open`,
        pillStyle,
        isOpen
      );

      const bodyDiv = document.createElement("div");
      bodyDiv.className = "room-accordion-body";
      bodyDiv.style.cssText = `padding:0.85rem;display:${isOpen ? "flex" : "none"};flex-direction:column;gap:0.55rem;background:#ffffff;`;

      room.slots.forEach((slot) => {
        const passed = slot.is_passed || isTimeSlotPassed(targetDateStr, slot.start_time);
        const row = document.createElement("div");

        if (!slot.is_available && slot.booking_status === "own_pending") {
          row.className = "hourly-slot-row pending";
          row.style.cssText =
            "display:flex;align-items:center;justify-content:space-between;gap:1rem;padding:0.72rem 1rem;border:1px solid #fde68a;border-left:4px solid #d97706;border-radius:8px;background:#fffbeb;";
          row.innerHTML = `
            <div style="display:flex;align-items:center;gap:1.5rem;flex-wrap:wrap;">
              <span style="color:#111827;font-weight:700;min-width:165px;">${slot.label}</span>
              <span style="color:#b45309;font-weight:600;font-size:0.92rem;">
                Your Pending Request: ${formatSubjectCode(slot.subject_code || "")}
              </span>
            </div>
          `;
        } else if (!slot.is_available) {
          row.className = "hourly-slot-row booked";
          row.style.cssText =
            "display:flex;align-items:center;justify-content:space-between;gap:1rem;padding:0.72rem 1rem;border:1px solid #fecaca;border-left:4px solid var(--maroon,#7b1113);border-radius:8px;background:#fef2f2;";
          const statusPrefix = slot.is_evsu_official ? "Official EVSU Class" : "Scheduled";
          row.innerHTML = `
            <div style="display:flex;align-items:center;gap:1.5rem;flex-wrap:wrap;">
              <span style="color:#111827;font-weight:700;min-width:165px;">${slot.label}</span>
              <span style="color:#b91c1c;font-weight:600;font-size:0.92rem;">
                ${statusPrefix}: ${formatSubjectCode(slot.subject_code || "")} (${slot.instructor_name || "Instructor"})
              </span>
            </div>
          `;
        } else if (passed) {
          row.className = "hourly-slot-row passed";
          row.style.cssText =
            "display:flex;align-items:center;justify-content:space-between;gap:1rem;padding:0.72rem 1rem;border:1px solid #e5e7eb;border-radius:8px;background:#f9fafb;opacity:0.75;";
          row.innerHTML = `
            <div style="display:flex;align-items:center;gap:1.5rem;flex-wrap:wrap;">
              <span style="color:#6b7280;font-weight:700;min-width:165px;">${slot.label}</span>
              <span style="color:#9ca3af;font-size:0.9rem;">Time Passed</span>
            </div>
          `;
        } else {
          row.className = "hourly-slot-row available";
          row.style.cssText =
            "display:flex;align-items:center;justify-content:space-between;gap:1rem;padding:0.72rem 1rem;border:1px solid #e5e7eb;border-radius:8px;background:#ffffff;";

          const competingNote =
            slot.pending_count && slot.pending_count > 0
              ? `No schedule (Available · ${slot.pending_count} competing request${slot.pending_count > 1 ? "s" : ""})`
              : "No schedule (Available)";

          const leftGroup = document.createElement("div");
          leftGroup.style.cssText = "display:flex;align-items:center;gap:1.5rem;flex-wrap:wrap;";
          leftGroup.innerHTML = `
            <span style="color:#111827;font-weight:700;min-width:165px;">${slot.label}</span>
            <span style="color:#6b7280;font-size:0.92rem;">${competingNote}</span>
          `;

          const reqBtn = document.createElement("button");
          reqBtn.type = "button";
          reqBtn.style.whiteSpace = "nowrap";

          if (canReserve) {
            reqBtn.className = "btn btn-primary btn-sm";
            reqBtn.innerHTML = `<iconify-icon icon="mdi:plus-circle-outline"></iconify-icon> Request Schedule`;
            reqBtn.addEventListener("click", () => openBookingDrawer(room, targetDateStr, slot.start_time));
          } else {
            reqBtn.className = "btn btn-sm";
            reqBtn.disabled = true;
            reqBtn.setAttribute("aria-disabled", "true");
            reqBtn.title = "Reservation requests are disabled by the Master Administrator.";
            reqBtn.style.cssText =
              "white-space:nowrap;background-color:#cbd5e1;color:#64748b;border:1px solid #cbd5e1;cursor:not-allowed;opacity:0.75;";
            reqBtn.innerHTML = `<iconify-icon icon="mdi:calendar-remove"></iconify-icon> Request Disabled`;
          }

          row.appendChild(leftGroup);
          row.appendChild(reqBtn);
        }

        bodyDiv.appendChild(row);
      });

      headerBtn.addEventListener("click", () => {
        const nowOpen = item.classList.toggle("open");
        bodyDiv.style.display = nowOpen ? "flex" : "none";
        const chev = headerBtn.querySelector(".accordion-chevron");
        if (chev) {
          chev.style.transform = nowOpen ? "rotate(180deg)" : "rotate(0deg)";
        }
      });

      item.appendChild(headerBtn);
      item.appendChild(bodyDiv);
      roomAccordionContainer.appendChild(item);
    });
  }

  async function voidReservationFromModal(reservationId, targetDateStr, roomNameToKeepOpen) {
    if (!reservationId) return;
    const confirmed = window.confirm("Void this approved reservation and free the room slot?");
    if (!confirmed) return;

    try {
      const res = await fetch(`/api/admin/reservations/${encodeURIComponent(reservationId)}/void`, {
        method: "POST",
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok || data.ok === false) {
        window.alert(data.detail || "Unable to void reservation.");
        return;
      }

      try {
        localStorage.setItem("evsu_reservation_sync", String(Date.now()));
      } catch (_) {}

      await fetchBookedDatesForMonth(currentYear, currentMonth);
      renderCalendar();
      if (targetDateStr) {
        await openDateModal(targetDateStr, roomNameToKeepOpen);
      }
    } catch (_) {
      window.alert("Network error while voiding reservation.");
    }
  }

  function renderPublicRooms(rooms, targetDateStr = activeModalDate, openRoomName = null) {
    if (!roomAccordionContainer) return;
    roomAccordionContainer.innerHTML = "";

    rooms.forEach((room) => {
      const isOpen = openRoomName !== null && room.room_name === openRoomName;
      const schedules = room.schedules || [];
      const item = document.createElement("div");
      item.className = "room-accordion-item" + (isOpen ? " open" : "");
      item.style.cssText =
        "border:1px solid #e5e7eb;border-radius:10px;overflow:hidden;margin-bottom:0.75rem;background:#ffffff;";

      const pillStyle =
        "background:rgba(255,255,255,0.18);color:#ffffff;padding:0.24rem 0.75rem;border-radius:999px;font-size:0.78rem;font-weight:700;";
      const badgeLabel =
        schedules.length > 0 ? `${schedules.length} Class${schedules.length > 1 ? "es" : ""}` : "Open All Day";
      const headerBtn = createRoomAccordionHeader(room.room_name, badgeLabel, pillStyle, isOpen);

      const bodyDiv = document.createElement("div");
      bodyDiv.className = "room-accordion-body";
      bodyDiv.style.cssText = `padding:0.85rem;display:${isOpen ? "flex" : "none"};flex-direction:column;gap:0.55rem;background:#ffffff;`;

      if (schedules.length === 0) {
        bodyDiv.innerHTML = `<p class="muted" style="padding:0.4rem 0;margin:0;">No classes scheduled for this room on this date.</p>`;
      } else {
        schedules.forEach((s) => {
          const row = document.createElement("div");
          row.className = "hourly-slot-row booked";
          row.style.cssText =
            "display:flex;align-items:center;justify-content:space-between;gap:1rem;padding:0.72rem 1rem;border:1px solid #fecaca;border-left:4px solid var(--maroon,#7b1113);border-radius:8px;background:#fef2f2;";

          const leftGroup = document.createElement("div");
          leftGroup.style.cssText = "display:flex;align-items:center;gap:1rem;flex-wrap:wrap;flex:1;min-width:0;";
          leftGroup.innerHTML = `
            <span style="color:#111827;font-weight:700;min-width:155px;">${s.time_label || `${s.start_time} – ${s.end_time}`}</span>
            <span style="color:#991b1b;font-weight:600;font-size:0.92rem;">
              ${formatSubjectCode(s.subject_code)} &mdash; ${s.purpose} (${s.instructor_name})
            </span>
          `;
          row.appendChild(leftGroup);

          const reservationId = s.id ?? s.reservation_id;
          // Official EVSU semester schedules cannot be voided; show badge instead
          if (s.is_evsu_official) {
            const evsuBadge = document.createElement("span");
            evsuBadge.style.cssText =
              "flex-shrink:0;white-space:nowrap;background:#fef3c7;color:#92400e;border:1px solid #fcd34d;padding:0.35rem 0.75rem;border-radius:6px;font-weight:700;font-size:0.8rem;display:inline-flex;align-items:center;gap:0.3rem;";
            evsuBadge.title = "Official EVSU system-generated semester schedule (non-voidable)";
            evsuBadge.innerHTML = `<iconify-icon icon="mdi:shield-lock-outline"></iconify-icon> Official EVSU`;
            row.appendChild(evsuBadge);
          } else if (isAdmin && reservationId) {
            const voidBtn = document.createElement("button");
            voidBtn.type = "button";
            voidBtn.className = "btn btn-danger btn-sm";
            voidBtn.style.cssText =
              "flex-shrink:0;white-space:nowrap;background:#dc2626;color:#ffffff;border:none;padding:0.42rem 0.85rem;border-radius:6px;font-weight:700;font-size:0.84rem;cursor:pointer;display:inline-flex;align-items:center;gap:0.3rem;";
            voidBtn.innerHTML = `<iconify-icon icon="mdi:cancel"></iconify-icon> Void`;
            voidBtn.addEventListener("click", () =>
              voidReservationFromModal(reservationId, targetDateStr, room.room_name)
            );
            row.appendChild(voidBtn);
          }

          bodyDiv.appendChild(row);
        });
      }

      headerBtn.addEventListener("click", () => {
        const nowOpen = item.classList.toggle("open");
        bodyDiv.style.display = nowOpen ? "flex" : "none";
        const chev = headerBtn.querySelector(".accordion-chevron");
        if (chev) {
          chev.style.transform = nowOpen ? "rotate(180deg)" : "rotate(0deg)";
        }
      });

      item.appendChild(headerBtn);
      item.appendChild(bodyDiv);
      roomAccordionContainer.appendChild(item);
    });
  }

  async function openDateModal(isoDate, openRoomName = null) {
    if (!modalBackdrop || !roomAccordionContainer) return;
    activeModalDate = isoDate;
    if (bookingDrawer) bookingDrawer.style.display = "none";

    if (modalDateHeading) {
      modalDateHeading.textContent = "Loading schedules...";
    }
    roomAccordionContainer.innerHTML = `<p class="muted">Fetching room availability...</p>`;
    modalBackdrop.classList.add("open");
    modalBackdrop.setAttribute("aria-hidden", "false");

    const endpoint =
      mode === "instructor"
        ? `/api/instructor/schedules/hourly?target_date=${encodeURIComponent(isoDate)}`
        : `/api/schedules/by-date?target_date=${encodeURIComponent(isoDate)}`;

    try {
      const res = await fetch(endpoint);
      if (!res.ok) throw new Error("Failed to load schedules");
      const data = await res.json();

      if (data.server_now) {
        syncServerClock(data.server_now);
      }
      if (modalDateHeading) {
        modalDateHeading.textContent = data.formatted_date || isoDate;
      }

      activeModalRooms = data.rooms || [];
      if (mode === "instructor") {
        renderInstructorRooms(activeModalRooms, isoDate);
      } else {
        renderPublicRooms(activeModalRooms, isoDate, openRoomName);
      }
    } catch (_) {
      roomAccordionContainer.innerHTML = `<div class="alert alert-danger">Unable to load room availability right now.</div>`;
    }
  }

  // Keep calendar in sync if a reservation is voided/approved in another tab (e.g. /admin/requests)
  window.addEventListener("storage", async (e) => {
    if (e.key === "evsu_reservation_sync") {
      await fetchBookedDatesForMonth(currentYear, currentMonth);
      renderCalendar();
      if (activeModalDate && modalBackdrop && modalBackdrop.classList.contains("open")) {
        await openDateModal(activeModalDate);
      }
    }
  });

  setInterval(() => {
    if (
      mode === "instructor" &&
      activeModalDate &&
      modalBackdrop &&
      modalBackdrop.classList.contains("open") &&
      activeModalRooms.length > 0
    ) {
      renderInstructorRooms(activeModalRooms, activeModalDate);
    }
  }, 30000);

  renderCalendar();
});