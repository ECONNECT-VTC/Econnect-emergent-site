import { useCallback, useEffect, useState } from 'react';
import { useSearchParams, useParams, Link } from 'react-router-dom';
import axios from 'axios';
import { Button } from '@/components/ui/button';
import { Dialog, DialogContent, DialogHeader, DialogTitle } from '@/components/ui/dialog';
import { Input } from '@/components/ui/input';
import { Textarea } from '@/components/ui/textarea';
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select';
import { CalendarCheck, CarSimple, CheckCircle, MapPin, User, DownloadSimple, Trash } from '@phosphor-icons/react';
import API_URL from '@/config';
import BookingComments from '@/components/BookingComments';
import { COURSE_STATUS_LABELS, COURSE_STATUS_STYLES, isStatusAtOrAfter, normalizeCourseStatus, statusEquals } from '../../utils/courseWorkflow';
import {
  findPriceEstimateForCategory,
  getCategoryDisplayName,
  getVehicleCategoryImageUrl,
  getVehicleCategoryPresentation,
} from '@/utils/vehicleCategories';
import { useAuth } from '@/contexts/AuthContext';
import { downloadInvoicePdf } from '@/utils/invoiceGenerator';
import {
  formatPaymentMethodLabel,
  normalizeEditablePaymentStatus,
  normalizePaymentMethod,
  PAYMENT_METHOD_OPTIONS,
  PAYMENT_STATUS_OPTIONS,
} from '@/utils/paymentUtils';
import { buildAdminEstimatePriceQuery, toOptionalNumber } from './adminBookingUtils';
import { logApiError, parseApiError } from '../../utils/apiErrors';

import useBookingFormMap from '@/hooks/useBookingFormMap';
import ReservationLocationFields from '@/components/ReservationLocationFields';
import PassengerDetails, { passengerDetailsError } from '@/components/PassengerDetails';
import ChargeDraftEditor from '@/components/ChargeDraftEditor';
import { ArriveButton, WaitingTimer, RouteChangeNotice, AdminOperationReviews } from '@/components/BookingOperations';
import { BookingDatePicker, BookingTimePicker } from '@/components/BookingDateTimePicker';

const describeLoadFailure = (label, error) => `${label} : ${parseApiError(error, 'Erreur inconnue')}`;
const canReplaceDriver = (booking) => statusEquals(booking?.status, 'ASSIGNED')
  && Boolean(booking.driver_id) && !booking.fulfilled_by_admin && !booking.waiting;
const PAYMENT_AWAITING_STATUSES = ['pending', 'partially_paid'];
const normalizeAmount = (value) => {
  const parsed = Number(value);
  return Number.isFinite(parsed) ? parsed : 0;
};
const formatAmount = (value) => `${normalizeAmount(value).toFixed(2)} €`;

const isoPickupDate = (value) => {
  const match = /^(\d{2})\/(\d{2})\/(\d{4})$/.exec(String(value || ''));
  return match ? `${match[3]}-${match[2]}-${match[1]}` : '';
};

const getInitialCreateForm = () => ({
  client_name: '',
  client_email: '',
  client_phone: '',
  pickup_address: '',
  dropoff_address: '',
  pickup_date: '',
  pickup_time: '',
  transfer_type: 'simple',
  vehicle_category_id: '',
  notes: '',
  estimated_price: '',
  distance_km: '',
  duration_minutes: '',
  disposition_hours: '',
  passenger_count: '1',
  baby_seat_count: '0',
  child_count: '0',
  infant_count: '0',
  booster_seat_count: '0',
  payment_mode: 'deferred',
  payment_method: '',
  payment_status: 'pending',
});

const pickupDateObject = (value) => {
  const iso = isoPickupDate(value);
  return iso ? new Date(`${iso}T12:00:00`) : null;
};

const pickupDateValue = (date) => (
  `${String(date.getDate()).padStart(2, '0')}/${String(date.getMonth() + 1).padStart(2, '0')}/${date.getFullYear()}`
);

const AdminBookings = () => {
  const { lang = 'fr' } = useParams();
  const { user } = useAuth();
  const [searchParams] = useSearchParams();
  const [bookings, setBookings] = useState([]);
  const [clients, setClients] = useState([]);
  const [drivers, setDrivers] = useState([]);
  const [vehicleCategories, setVehicleCategories] = useState([]);
  const [loading, setLoading] = useState(true);
  const [filter, setFilter] = useState(searchParams.get('status') || 'all');
  const [createDialogOpen, setCreateDialogOpen] = useState(false);
  const [createForm, setCreateForm] = useState(getInitialCreateForm);
  const [selectedClientId, setSelectedClientId] = useState('');
  const [creating, setCreating] = useState(false);
  const [assignDialogOpen, setAssignDialogOpen] = useState(false);
  const [selectedBooking, setSelectedBooking] = useState(null);
  const [selectedDriver, setSelectedDriver] = useState('');
  const [assigning, setAssigning] = useState(false);
  const [cancellationDialogOpen, setCancellationDialogOpen] = useState(false);
  const [cancellationAction, setCancellationAction] = useState('approve');
  const [refundAmount, setRefundAmount] = useState('');
  const [retainSupplementary, setRetainSupplementary] = useState(false);
  const [error, setError] = useState('');
  const [successMessage, setSuccessMessage] = useState('');
  const [adminCancelDialogOpen, setAdminCancelDialogOpen] = useState(false);
  const [adminCancelReason, setAdminCancelReason] = useState('');
  const [adminCancelRefundAmount, setAdminCancelRefundAmount] = useState('');
  const [bookingToAdminCancel, setBookingToAdminCancel] = useState(null);
  const [editDialogOpen, setEditDialogOpen] = useState(false);
  const [editingBooking, setEditingBooking] = useState(null);
  const [editForm, setEditForm] = useState({});
  const createMap = useBookingFormMap(createForm, setCreateForm);
  const editMap = useBookingFormMap(editForm, setEditForm);
  const [editSubmitting, setEditSubmitting] = useState(false);
  const [adminFleet, setAdminFleet] = useState([]);
  const [assignSelfDialogOpen, setAssignSelfDialogOpen] = useState(false);
  const [bookingToAssignSelf, setBookingToAssignSelf] = useState(null);
  const [selectedFleetVehicle, setSelectedFleetVehicle] = useState('');
  const [assignSelfDriverName, setAssignSelfDriverName] = useState('');
  const [assigningSelf, setAssigningSelf] = useState(false);
  const [paymentDialogOpen, setPaymentDialogOpen] = useState(false);
  const [bookingToRecordPayment, setBookingToRecordPayment] = useState(null);
  const [receivedAmount, setReceivedAmount] = useState('');
  const [paymentNote, setPaymentNote] = useState('');
  const [paymentSubmitting, setPaymentSubmitting] = useState(false);
  const [statusUpdatingId, setStatusUpdatingId] = useState('');
  const [documentActionId, setDocumentActionId] = useState('');
  const [deletingBookingId, setDeletingBookingId] = useState('');

  const fetchData = useCallback(async (includeUnpaidPending = false) => {
    setLoading(true);
    try {
      setError('');
      const bookingParams = includeUnpaidPending ? { include_unpaid_pending: true } : undefined;
      const [bookingsRes, driversRes, clientsRes, categoriesRes] = await Promise.allSettled([
        axios.get(`${API_URL}/api/admin/bookings`, { withCredentials: true, params: bookingParams }),
        axios.get(`${API_URL}/api/admin/drivers`, { withCredentials: true }),
        axios.get(`${API_URL}/api/admin/clients`, { withCredentials: true }),
        axios.get(`${API_URL}/api/vehicle-categories`, { withCredentials: true })
      ]);

      const secondaryFailures = [];

      if (bookingsRes.status === 'fulfilled') {
        setBookings(bookingsRes.value.data);
      } else {
        setBookings([]);
        secondaryFailures.push(describeLoadFailure('Réservations', bookingsRes.reason));
        logApiError('AdminBookings.fetchData.bookings', bookingsRes.reason);
      }

      if (driversRes.status === 'fulfilled') {
        setDrivers(driversRes.value.data);
      } else {
        setDrivers([]);
        secondaryFailures.push(describeLoadFailure('Chauffeurs', driversRes.reason));
        logApiError('AdminBookings.fetchData.drivers', driversRes.reason);
      }

      if (clientsRes.status === 'fulfilled') {
        setClients(clientsRes.value.data);
      } else {
        setClients([]);
        secondaryFailures.push(describeLoadFailure('Clients', clientsRes.reason));
        logApiError('AdminBookings.fetchData.clients', clientsRes.reason);
      }

      if (categoriesRes.status === 'fulfilled') {
        setVehicleCategories(categoriesRes.value.data);
      } else {
        setVehicleCategories([]);
        secondaryFailures.push(describeLoadFailure('Gammes de véhicule', categoriesRes.reason));
        logApiError('AdminBookings.fetchData.vehicleCategories', categoriesRes.reason);
      }

      if (secondaryFailures.length > 0) {
        setError(secondaryFailures.join(' | '));
      }
    } catch (err) {
      setError(parseApiError(err, 'Impossible de charger les réservations'));
      logApiError('AdminBookings.fetchData', err);
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => { fetchData(filter === 'awaiting_payment'); }, [fetchData, filter]);

  useEffect(() => {
    if (!createDialogOpen) return;
    const queryString = buildAdminEstimatePriceQuery({
      transferType: createForm.transfer_type,
      distanceKm: createForm.distance_km,
      durationMinutes: createForm.duration_minutes,
      dispositionHours: createForm.disposition_hours,
    });
    if (!queryString) return;

    const controller = new AbortController();
    const debounceTimer = setTimeout(async () => {
      try {
        const response = await axios.post(
          `${API_URL}/api/estimate-price?${queryString}`,
          {},
          { withCredentials: true, signal: controller.signal },
        );
        if (controller.signal.aborted) return;
        const estimates = Array.isArray(response.data) ? response.data : [];
        if (estimates.length === 0) return;

        const selectedCategory = vehicleCategories.find((category) => category.id === createForm.vehicle_category_id);
        const selectedEstimate = createForm.vehicle_category_id
          ? (
            findPriceEstimateForCategory(
              estimates,
              createForm.vehicle_category_id,
              selectedCategory?.name,
            )
          )
          : estimates[0];
        const estimatedPrice = toOptionalNumber(selectedEstimate?.final_price);
        if (estimatedPrice === null) return;

        setCreateForm((prev) => ({ ...prev, estimated_price: String(estimatedPrice) }));
      } catch (err) {
        if (!controller.signal.aborted && !axios.isCancel(err)) {
          setError(parseApiError(err, 'Calcul du tarif indisponible. Vous pouvez conserver un prix manuel.'));
          logApiError('AdminBookings.estimatePrice', err);
        }
      }
    }, 450);

    return () => { clearTimeout(debounceTimer); controller.abort(); };
  }, [
    createDialogOpen,
    createForm.transfer_type,
    createForm.distance_km,
    createForm.duration_minutes,
    createForm.disposition_hours,
    createForm.vehicle_category_id,
    vehicleCategories,
  ]);

  const updateCreateField = (field, value) => {
    setCreateForm((prev) => (
      field === 'passenger_count'
        ? {
          ...prev,
          passenger_count: value,
          baby_seat_count: String(Math.min(Number(prev.baby_seat_count), Number(value) || 0)),
        }
        : { ...prev, [field]: value }
    ));
  };

  const handleSelectedClientChange = (value) => {
    if (value === 'manual') {
      setSelectedClientId('');
      setCreateForm((prev) => ({
        ...prev,
        client_name: '',
        client_email: '',
        client_phone: ''
      }));
      return;
    }

    const client = clients.find((entry) => entry.id === value);
    setSelectedClientId(value);
    if (!client) return;

    setCreateForm((prev) => ({
      ...prev,
      client_name: client.name || '',
      client_email: client.email || '',
      client_phone: client.phone || ''
    }));
  };

  const handleCreateDialogOpenChange = (open) => {
    setCreateDialogOpen(open);
    if (!open) {
      createMap.reset();
      setSelectedClientId('');
      setCreateForm(getInitialCreateForm());
    }
  };

  const handleCreateBooking = async () => {
    const passengerError = passengerDetailsError(createForm.passenger_count, createForm.child_count, createForm.infant_count, createForm.baby_seat_count, createForm.booster_seat_count);
    if (passengerError) { setError(passengerError); return; }
    if (!createMap.valid) {
      setError('Choisissez et géocodez les deux adresses avant de créer la réservation.');
      return;
    }
    setCreating(true);
    setError('');
    try {
      await axios.post(
        `${API_URL}/api/admin/bookings`,
        {
          ...createForm,
          ...createMap.coordinatePayload(),
          vehicle_category_id: createForm.vehicle_category_id || null,
          estimated_price: toOptionalNumber(createForm.estimated_price),
          distance_km: toOptionalNumber(createForm.distance_km),
          duration_minutes: toOptionalNumber(createForm.duration_minutes),
          disposition_hours: toOptionalNumber(createForm.disposition_hours),
          passenger_count: Number(createForm.passenger_count),
          baby_seat_count: Number(createForm.baby_seat_count),
          adult_count: Number(createForm.passenger_count) - Number(createForm.child_count) - Number(createForm.infant_count),
          child_count: Number(createForm.child_count),
          infant_count: Number(createForm.infant_count),
          booster_seat_count: Number(createForm.booster_seat_count),
          payment_mode: createForm.payment_mode || 'deferred',
          payment_method: normalizePaymentMethod(createForm.payment_method) || null,
          payment_status: createForm.payment_status || 'pending',
        },
        { withCredentials: true }
      );
      handleCreateDialogOpenChange(false);
      fetchData();
    } catch (err) {
      setError(parseApiError(err, 'Impossible de créer la réservation'));
      logApiError('AdminBookings.handleCreateBooking', err);
    } finally {
      setCreating(false);
    }
  };

  const sendQuote = async (bookingId) => {
    setDocumentActionId(bookingId);
    setError('');
    try {
      await axios.post(`${API_URL}/api/courses/${bookingId}/quote`, {}, { withCredentials: true });
      downloadInvoicePdf(API_URL, bookingId, 'quote');
      fetchData();
    } catch (err) {
      setError(parseApiError(err, 'Impossible d’auto-affecter la réservation'));
      logApiError('AdminBookings.handleAssignSelf', err);
    } finally {
      setDocumentActionId('');
    }
  };

  const validateQuote = async (bookingId) => {
    setDocumentActionId(bookingId);
    setError('');
    try {
      await axios.patch(
        `${API_URL}/api/courses/${bookingId}/status`,
        { status: 'QUOTE_ACCEPTED' },
        { withCredentials: true }
      );
      fetchData();
    } catch (err) {
      setError(parseApiError(err, 'Impossible de charger le détail de la réservation'));
      logApiError('AdminBookings.openEditDialog', err);
    } finally {
      setDocumentActionId('');
    }
  };

  const openAssignSelfDialog = async (booking) => {
    setBookingToAssignSelf(booking);
    setSelectedFleetVehicle('');
    setAssignSelfDriverName(user?.name || '');
    try {
      const res = await axios.get(`${API_URL}/api/admin/fleet`, { withCredentials: true });
      setAdminFleet(res.data);
    } catch {
      setAdminFleet([]);
    }
    setAssignSelfDialogOpen(true);
  };

  const assignSelf = async () => {
    if (!bookingToAssignSelf) return;
    setAssigningSelf(true);
    setError('');
    try {
      await axios.post(
        `${API_URL}/api/admin/bookings/${bookingToAssignSelf.id}/assign-self`,
        { vehicle_id: selectedFleetVehicle || null, driver_display_name: assignSelfDriverName },
        { withCredentials: true }
      );
      setAssignSelfDialogOpen(false);
      setBookingToAssignSelf(null);
      setAssignSelfDriverName('');
      fetchData();
    } catch (err) {
      setError(parseApiError(err, 'Impossible d’assigner le chauffeur'));
      logApiError('AdminBookings.handleAssignBooking', err);
    } finally {
      setAssigningSelf(false);
    }
  };

  const updateAdminTripStatus = async (bookingId, status) => {
    setStatusUpdatingId(bookingId);
    setError('');
    try {
      await axios.put(
        `${API_URL}/api/admin/bookings/${bookingId}/status`,
        { status },
        { withCredentials: true }
      );
      fetchData();
    } catch (err) {
      setError(parseApiError(err, 'Impossible de traiter l’annulation'));
      logApiError('AdminBookings.handleCancellationDecision', err);
    } finally {
      setStatusUpdatingId('');
    }
  };

  const openAssignDialog = async (booking) => {
    setError('');
    setSuccessMessage('');
    const replacing = canReplaceDriver(booking);
    // Refresh the booking data first to avoid assigning a stale-status booking (Bug 2 fix)
    try {
      const [bookingsRes] = await Promise.all([
        axios.get(`${API_URL}/api/admin/bookings`, { withCredentials: true }),
      ]);
      setBookings(bookingsRes.data);
      const freshBooking = bookingsRes.data.find((b) => b.id === booking.id);
      if (!freshBooking) {
        setError('Course introuvable. La liste a été actualisée.');
        return;
      }
      const allowed = replacing
        ? canReplaceDriver(freshBooking) && freshBooking.driver_id === booking.driver_id
        : statusEquals(freshBooking.status, 'QUOTE_ACCEPTED') || statusEquals(freshBooking.status, 'ORDER_ISSUED');
      if (!allowed) {
        setError('Le statut ou l’affectation de la course a changé. La liste a été actualisée.');
        return;
      }
      setSelectedBooking(freshBooking);
    } catch (err) {
      setError(parseApiError(err, 'Impossible de vérifier l’affectation de la course.'));
      return;
    }
    setSelectedDriver('');
    setAssignDialogOpen(true);
  };

  const assignDriver = async () => {
    if (!selectedBooking || !selectedDriver) return;
    setAssigning(true);
    setError('');
    try {
      const payload = { driver_id: selectedDriver };
      if (canReplaceDriver(selectedBooking)) payload.expected_driver_id = selectedBooking.driver_id;
      const { data } = await axios.put(`${API_URL}/api/admin/bookings/${selectedBooking.id}/assign`, payload, { withCredentials: true });
      setAssignDialogOpen(false);
      setSelectedBooking(null);
      setSelectedDriver('');
      await fetchData(filter === 'awaiting_payment');
      if (data?.warning || data?.email_warning) {
        const missing = [
          data?.client_email_sent ? null : 'client',
          data?.driver_email_sent ? null : 'chauffeur',
        ].filter(Boolean).join(' et ');
        setError(`${data.message}${missing ? ` Email non confirmé pour : ${missing}.` : ''}`);
      }
      else if (data?.message) setSuccessMessage(data.message);
    } catch (err) {
      setAssignDialogOpen(false);
      await fetchData(filter === 'awaiting_payment');
      setError(parseApiError(err, 'Impossible de modifier l’affectation. La liste a été actualisée.'));
    } finally {
      setAssigning(false);
    }
  };

  const openCancellationDialog = (booking, action) => {
    setSelectedBooking(booking);
    setCancellationAction(action);
    setRefundAmount('');
    setRetainSupplementary(false);
    setCancellationDialogOpen(true);
  };

  const handleCancellationDecision = async () => {
    if (!selectedBooking) return;

    setError('');
    try {
      await axios.put(
        `${API_URL}/api/admin/bookings/${selectedBooking.id}/cancellation`,
        {
          approved: cancellationAction === 'approve',
          refund_amount:
            cancellationAction === 'approve'
            && ['paid', 'partially_paid'].includes(selectedBooking?.payment_status)
            && selectedBooking?.stripe_payment_intent_id
            && refundAmount !== ''
              ? Number(refundAmount)
              : null,
          retain_supplementary_invoices: retainSupplementary,
        },
        { withCredentials: true }
      );
      setCancellationDialogOpen(false);
      setSelectedBooking(null);
      setRefundAmount('');
      fetchData();
    } catch (err) {
      setError(parseApiError(err, 'Impossible de mettre à jour la réservation'));
      logApiError('AdminBookings.handleEditBooking', err);
    }
  };

  const openAdminCancelDialog = (booking) => {
    setBookingToAdminCancel(booking);
    setAdminCancelReason('');
    setAdminCancelRefundAmount('');
    setRetainSupplementary(false);
    setAdminCancelDialogOpen(true);
  };

  const openEditDialog = (booking) => {
    editMap.restoreBooking(booking);
    setEditingBooking(booking);
    setEditForm({
      pickup_address: booking.pickup_address || '',
      dropoff_address: booking.dropoff_address || '',
      pickup_date: booking.pickup_date || '',
      pickup_time: booking.pickup_time || '',
      notes: booking.notes || '',
      estimated_price: booking.estimated_price != null ? String(booking.estimated_price) : '',
      payment_method: normalizePaymentMethod(booking.payment_method),
      payment_status: normalizeEditablePaymentStatus(booking.payment_status),
    });
    setEditDialogOpen(true);
  };

  const handleEditSubmit = async () => {
    if (!editingBooking) return;
    if (!editMap.valid) {
      setError('Choisissez et géocodez les deux adresses avant d’enregistrer.');
      return;
    }
    setEditSubmitting(true);
    setError('');
    try {
      const payload = {
        ...editForm, ...editMap.coordinatePayload(),
        distance_km: toOptionalNumber(editForm.distance_km),
        duration_minutes: toOptionalNumber(editForm.duration_minutes),
      };
      if (payload.estimated_price !== '') payload.estimated_price = Number(payload.estimated_price);
      else delete payload.estimated_price;
      payload.payment_method = normalizePaymentMethod(payload.payment_method) || null;
      payload.payment_status = payload.payment_status || 'pending';
      await axios.put(`${API_URL}/api/admin/bookings/${editingBooking.id}`, payload, { withCredentials: true });
      setEditDialogOpen(false);
      setEditingBooking(null);
      fetchData();
    } catch (err) {
      setError(parseApiError(err, 'Impossible d’annuler la réservation'));
      logApiError('AdminBookings.handleAdminCancelBooking', err);
    } finally {
      setEditSubmitting(false);
    }
  };

  const handleAdminCancellation = async () => {
    if (!bookingToAdminCancel) return;
    setError('');
    try {
      await axios.put(
        `${API_URL}/api/admin/bookings/${bookingToAdminCancel.id}/cancel`,
        {
          cancellation_reason: adminCancelReason || null,
          retain_supplementary_invoices: retainSupplementary,
          refund_amount:
            ['paid', 'partially_paid'].includes(bookingToAdminCancel.payment_status)
            && bookingToAdminCancel.stripe_payment_intent_id
            && adminCancelRefundAmount !== ''
              ? Number(adminCancelRefundAmount)
              : null,
        },
        { withCredentials: true }
      );
      setAdminCancelDialogOpen(false);
      setBookingToAdminCancel(null);
      setAdminCancelReason('');
      setAdminCancelRefundAmount('');
      fetchData();
    } catch (err) {
      setError(parseApiError(err, 'Impossible d’annuler la réservation'));
      logApiError('AdminBookings.handleAdminCancelBooking', err);
    }
  };

  const openPaymentDialog = (booking) => {
    const remainingAmount = normalizeAmount(booking.remaining_amount);
    setBookingToRecordPayment(booking);
    setReceivedAmount(remainingAmount > 0 ? String(remainingAmount) : '');
    setPaymentNote('');
    setPaymentDialogOpen(true);
  };

  const handleRecordPayment = async () => {
    if (!bookingToRecordPayment) return;
    setPaymentSubmitting(true);
    setError('');
    setSuccessMessage('');
    try {
      await axios.post(
        `${API_URL}/api/admin/bookings/${bookingToRecordPayment.id}/payment-received`,
        {
          amount: Number(receivedAmount),
          note: paymentNote.trim() || null,
        },
        { withCredentials: true }
      );
      setPaymentDialogOpen(false);
      setBookingToRecordPayment(null);
      setReceivedAmount('');
      setPaymentNote('');
      setSuccessMessage('Paiement client enregistré avec succès.');
      fetchData(filter === 'awaiting_payment');
    } catch (err) {
      setError(parseApiError(err, 'Impossible d’enregistrer le paiement reçu'));
      logApiError('AdminBookings.handleRecordPayment', err);
    } finally {
      setPaymentSubmitting(false);
    }
  };

  const filteredBookings = filter === 'all'
    ? bookings
    : filter === 'awaiting_payment'
      ? bookings.filter((b) => PAYMENT_AWAITING_STATUSES.includes(b.payment_status))
      : filter === 'PAID'
        ? bookings.filter((b) => statusEquals(b.status, 'PAID') || b.payment_status === 'paid')
      : bookings.filter((b) => normalizeCourseStatus(b.status) === filter);

  const deleteBooking = async (booking) => {
    const confirmed = window.confirm(
      `Supprimer la course de ${booking.client_name || 'ce client'} de la liste ? La session Stripe ouverte sera fermée et l’historique conservé.`,
    );
    if (!confirmed) return;
    setDeletingBookingId(booking.id);
    setError('');
    setSuccessMessage('');
    try {
      const { data } = await axios.delete(
        `${API_URL}/api/admin/bookings/${booking.id}`,
        { withCredentials: true },
      );
      setSuccessMessage(data?.message || 'Course retirée de la liste.');
      setBookings((current) => current.filter((item) => item.id !== booking.id));
    } catch (err) {
      setError(parseApiError(err, 'Impossible de supprimer cette course'));
      logApiError('AdminBookings.deleteBooking', err);
    } finally {
      setDeletingBookingId('');
    }
  };
  const editPaymentStatusOptions = editForm.payment_status === 'partially_paid' && !PAYMENT_STATUS_OPTIONS.some((option) => option.value === 'partially_paid')
    ? [...PAYMENT_STATUS_OPTIONS, { value: 'partially_paid', label: 'Paiement partiel' }]
    : PAYMENT_STATUS_OPTIONS;
  const canCreateBooking =
    createForm.client_name.trim() &&
    createForm.client_email.trim() &&
    createForm.pickup_address.trim() &&
    createForm.dropoff_address.trim() &&
    createForm.pickup_date.trim() &&
    createForm.pickup_time &&
    createForm.transfer_type && createMap.valid;
  const selectedCreateCategory = vehicleCategories.find((category) => category.id === createForm.vehicle_category_id) || null;
  const selectedCreateCategoryPresentation = getVehicleCategoryPresentation(selectedCreateCategory?.name);

  const getStatusBadge = (status) => {
    const normalized = normalizeCourseStatus(status);
    return <span className={`px-3 py-1 rounded-full text-xs font-medium ${COURSE_STATUS_STYLES[normalized] || 'bg-zinc-500/20 text-zinc-300'}`}>{COURSE_STATUS_LABELS[normalized] || normalized}</span>;
  };

  const getPaymentBadge = (paymentStatus) => {
    const styles = {
      pending: 'bg-yellow-500/20 text-yellow-300',
      partially_paid: 'bg-amber-500/20 text-amber-200',
      paid: 'bg-green-500/20 text-green-300',
      refunded: 'bg-emerald-500/20 text-emerald-300',
      partially_refunded: 'bg-emerald-500/20 text-emerald-300',
      failed: 'bg-red-500/20 text-red-300',
      not_required: 'bg-zinc-500/20 text-zinc-300',
    };
    const labels = {
      pending: 'Paiement en attente',
      partially_paid: 'Paiement partiel',
      paid: 'Payée',
      refunded: 'Remboursée',
      partially_refunded: 'Partiellement remboursée',
      failed: 'Paiement échoué',
      not_required: 'Sans paiement',
    };
    if (!paymentStatus) return null;
    return <span className={`px-3 py-1 rounded-full text-xs font-medium ${styles[paymentStatus] || 'bg-zinc-500/20 text-zinc-300'}`}>{labels[paymentStatus] || paymentStatus}</span>;
  };

  return (
    <div className="bg-[#0A0A0A] text-white min-h-full">
      {error && <div className="mb-4 bg-red-500/10 border border-red-500/50 text-red-400 px-4 py-2 rounded-lg text-sm">{error}</div>}
      {successMessage && <div className="mb-4 bg-green-500/10 border border-green-500/50 text-green-400 px-4 py-2 rounded-lg text-sm">{successMessage}</div>}

      <div className="flex flex-wrap justify-end gap-3 mb-4">
        <Button variant="outline" onClick={() => fetchData(filter === 'awaiting_payment')}>Actualiser les courses</Button>
        <Button className="bg-[#D4AF37] hover:bg-[#F0C74A] text-[#0A0A0A]" onClick={() => setCreateDialogOpen(true)}>
          + Nouvelle course
        </Button>
      </div>

      <div className="flex flex-wrap gap-2 mb-6">
        {['all', 'awaiting_payment', 'DRAFT', 'QUOTE_SENT', 'QUOTE_ACCEPTED', 'ORDER_ISSUED', 'ASSIGNED', 'IN_PROGRESS', 'COMPLETED', 'INVOICED', 'PAID', 'cancellation_requested', 'cancelled'].map((s) => (
          <button key={s} onClick={() => setFilter(s)} className={`px-4 py-2 rounded-lg text-sm font-medium ${filter === s ? 'bg-[#D4AF37] text-[#0A0A0A]' : 'bg-[#1E1E1E] text-[#A1A1AA]'}`}>
            {s === 'all' ? 'Toutes' :
              s === 'awaiting_payment' ? 'En attente de paiement' :
              s === 'DRAFT' ? 'Brouillons' :
              s === 'QUOTE_SENT' ? 'Devis envoyés' :
              s === 'QUOTE_ACCEPTED' ? 'Confirmées' :
              s === 'ORDER_ISSUED' ? 'Bon émis' :
              s === 'ASSIGNED' ? 'Assignées' :
              s === 'IN_PROGRESS' ? 'En cours' :
              s === 'COMPLETED' ? 'Terminées' :
              s === 'INVOICED' ? 'Facturées' :
              s === 'PAID' ? 'Payées' :
              s === 'cancellation_requested' ? 'Annulation demandée' : 'Annulées'}
          </button>
        ))}
      </div>

      {loading ? (
        <div className="text-center py-12 text-[#A1A1AA]">Chargement...</div>
      ) : filteredBookings.length === 0 ? (
        <div className="glass rounded-xl p-12 text-center">
          <CalendarCheck size={48} className="text-[#A1A1AA] mx-auto mb-4" />
          <p className="text-[#A1A1AA]">Aucune reservation</p>
        </div>
      ) : (
        <div className="space-y-4" data-testid="admin-bookings">
          {filteredBookings.map((booking) => {
            const awaitingAnyPayment = PAYMENT_AWAITING_STATUSES.includes(booking.payment_status);
            const paymentPending = booking.payment_status === 'pending';
            const paymentPartiallyReceived = booking.payment_status === 'partially_paid';
            const isBankTransferPending = paymentPending && normalizePaymentMethod(booking.payment_method) === 'virement';
            const isPostAssignmentStatus = ['ASSIGNED', 'IN_PROGRESS', 'COMPLETED', 'INVOICED']
              .some((status) => statusEquals(booking.status, status));
            const canSendQuote = statusEquals(booking.status, 'DRAFT') && !paymentPending;
            const canValidateQuote = statusEquals(booking.status, 'QUOTE_SENT') && !paymentPending;
            const canSelfAssign = statusEquals(booking.status, 'QUOTE_ACCEPTED') || statusEquals(booking.status, 'ORDER_ISSUED');
            const canDownloadQuote = isStatusAtOrAfter(booking.status, 'QUOTE_SENT');
            const bookingDriverName = booking.driver_display_name || booking.driver_name;
            const canRecordPayment = awaitingAnyPayment && ['COMPLETED', 'INVOICED', 'PAID'].some((status) => statusEquals(booking.status, status));
            const paidAmount = normalizeAmount(booking.paid_amount);
            const remainingAmount = normalizeAmount(booking.remaining_amount);

            return (
            <div key={booking.id} className="glass rounded-xl p-6">
              <div className="flex flex-wrap justify-between items-start gap-4 mb-4">
                <div>
                  <div className="flex items-center gap-2 mb-1">
                    <User size={18} className="text-[#D4AF37]" />
                    <span className="font-medium">{booking.client_name}</span>
                  </div>
                  <p className="text-sm text-[#A1A1AA]">{booking.client_email}</p>
                  <p className="text-sm text-[#D4AF37]">{booking.pickup_date} - {booking.pickup_time}</p>
                  {booking.driver_cancellation_reason && (
                    <p className="mt-2 max-w-xl rounded border border-amber-400/40 bg-amber-400/10 px-3 py-2 text-sm text-amber-200">
                      Retrait chauffeur : {booking.driver_cancellation_reason}
                    </p>
                  )}
                </div>
                <div className="flex items-center gap-2 flex-wrap justify-end">
                  {getStatusBadge(booking.status)}
                  {getPaymentBadge(booking.payment_status)}
                  {booking.fulfilled_by_admin && (
                    <span className="px-2 py-0.5 text-xs rounded-full bg-purple-500/20 text-purple-300">Admin</span>
                  )}

                  {canSendQuote && (
                    <Button
                      size="sm"
                      className="bg-[#D4AF37] hover:bg-[#F0C74A] text-[#0A0A0A]"
                      onClick={() => sendQuote(booking.id)}
                      disabled={documentActionId === booking.id}
                    >
                      <CheckCircle size={16} className="mr-1" />Envoyer le devis
                    </Button>
                  )}

                  {canValidateQuote && (
                    <Button
                      size="sm"
                      variant="outline"
                      className="border-sky-500/50 text-sky-300 hover:bg-sky-500/10"
                      onClick={() => validateQuote(booking.id)}
                      disabled={documentActionId === booking.id}
                    >
                      <CheckCircle size={16} className="mr-1" />Valider le devis
                    </Button>
                  )}

                  {canSelfAssign && (
                    <Button size="sm" variant="outline" className="border-purple-500/50 text-purple-300 hover:bg-purple-500/10" onClick={() => openAssignSelfDialog(booking)}>
                      <CheckCircle size={16} className="mr-1" />S'affecter (admin)
                    </Button>
                  )}

                  {booking.fulfilled_by_admin && statusEquals(booking.status, 'ASSIGNED') && (
                    <Button
                      size="sm"
                      className="bg-emerald-600 hover:bg-emerald-700 text-white"
                      onClick={() => updateAdminTripStatus(booking.id, 'IN_PROGRESS')}
                      disabled={statusUpdatingId === booking.id}
                    >
                      Démarrer la course
                    </Button>
                  )}

                  {booking.fulfilled_by_admin && statusEquals(booking.status, 'IN_PROGRESS') && (
                    <Button
                      size="sm"
                      className="bg-[#D4AF37] hover:bg-[#F0C74A] text-[#0A0A0A]"
                      onClick={() => updateAdminTripStatus(booking.id, 'COMPLETED')}
                      disabled={statusUpdatingId === booking.id}
                    >
                      Clôturer la course
                    </Button>
                  )}

                  {(canSelfAssign || canReplaceDriver(booking)) && (
                    <Button size="sm" className="bg-[#D4AF37] hover:bg-[#F0C74A] text-[#0A0A0A]" onClick={() => openAssignDialog(booking)} data-testid={`assign-btn-${booking.id}`}>
                      <CarSimple size={16} className="mr-1" />{canReplaceDriver(booking) ? 'Remplacer le chauffeur' : 'Assigner à un chauffeur'}
                    </Button>
                  )}

                  {booking.status === 'cancellation_requested' && (
                    <>
                      <Button size="sm" className="bg-green-600 hover:bg-green-700" onClick={() => openCancellationDialog(booking, 'approve')}>
                        Approuver annulation
                      </Button>
                      <Button size="sm" variant="outline" className="border-red-500/50 text-red-400 hover:bg-red-500/10" onClick={() => openCancellationDialog(booking, 'reject')}>
                        Refuser
                      </Button>
                    </>
                  )}

                  {(statusEquals(booking.status, 'DRAFT') || statusEquals(booking.status, 'QUOTE_SENT') || statusEquals(booking.status, 'QUOTE_ACCEPTED') || statusEquals(booking.status, 'ORDER_ISSUED') || statusEquals(booking.status, 'ASSIGNED')) && (
                    <Button
                      size="sm"
                      variant="outline"
                      className="border-red-500/50 text-red-400 hover:bg-red-500/10"
                      onClick={() => openAdminCancelDialog(booking)}
                    >
                      Annuler la course
                    </Button>
                  )}
                </div>
              </div>

              {paymentPending && statusEquals(booking.status, 'DRAFT') && (
                <p className="mb-4 rounded-lg border border-yellow-500/20 bg-yellow-500/10 px-3 py-2 text-xs text-yellow-200">
                  Paiement Stripe en attente de confirmation : cette réservation reste visible pour diagnostic mais ne peut pas encore être affectée.
                </p>
              )}
              {isBankTransferPending && isPostAssignmentStatus && (
                <p className="mb-4 rounded-lg border border-amber-500/20 bg-amber-500/10 px-3 py-2 text-xs text-amber-200">
                  Course affectée avec virement bancaire : paiement toujours en attente.
                </p>
              )}

              <div className="grid md:grid-cols-2 gap-4">
                <div className="flex items-start gap-3">
                  <MapPin size={20} className="text-green-400 mt-1" />
                  <div>
                    <p className="text-xs text-[#A1A1AA]">Depart</p>
                    <p className="text-sm">{booking.pickup_address}</p>
                  </div>
                </div>
                <div className="flex items-start gap-3">
                  <MapPin size={20} className="text-red-400 mt-1" />
                  <div>
                    <p className="text-xs text-[#A1A1AA]">Arrivee</p>
                    <p className="text-sm">{booking.dropoff_address}</p>
                  </div>
                </div>
              </div>

              {(booking.vehicle_category_name || bookingDriverName || booking.cancellation_reason || booking.refund_amount != null || booking.disposition_hours != null || booking.fulfilled_by_admin || booking.distance_km != null || booking.paid_amount != null || booking.remaining_amount != null || booking.passenger_count != null || booking.baby_seat_count != null) && (
                <div className="mt-4 pt-4 border-t border-white/10 space-y-1 text-sm">
                  {booking.passenger_count != null && (
                    <p className="text-[#A1A1AA]">👥 Passagers : <span className="text-white">{booking.passenger_count}</span></p>
                  )}
                  {booking.baby_seat_count != null && (
                    <p className="text-[#A1A1AA]">👶 Sièges bébé : <span className="text-white">{booking.baby_seat_count}</span></p>
                  )}
                  {booking.adult_count != null && <p className="text-[#A1A1AA]">Adultes : {booking.adult_count} · Enfants : {booking.child_count} · Bébés : {booking.infant_count} · Rehausseurs : {booking.booster_seat_count}</p>}
                  {booking.distance_km != null && !isNaN(Number(booking.distance_km)) && (
                    <p className="text-[#A1A1AA]">📍 Distance : <span className="text-white font-medium">{Number(booking.distance_km).toFixed(1)} km</span>
                      {booking.estimated_price != null && !isNaN(Number(booking.estimated_price)) && (
                        <span className="ml-3">💶 Prix estimé : <span className="text-[#D4AF37] font-medium">{Number(booking.estimated_price).toFixed(2)} €</span></span>
                      )}
                    </p>
                  )}
                  {booking.vehicle_category_name && (
                    <p className="text-[#A1A1AA]">🚘 Gamme: <span className="text-white">{getCategoryDisplayName(booking.vehicle_category_name)}</span></p>
                  )}
                  {booking.disposition_hours != null && (
                    <p className="text-[#A1A1AA]">⏱ Mise à disposition: <span className="text-white">{booking.disposition_hours}h</span></p>
                  )}
                  <p className="text-[#A1A1AA]">💳 Mode de paiement: <span className="text-white">{formatPaymentMethodLabel(booking.payment_method)}</span></p>
                  {(paymentPartiallyReceived || paidAmount > 0 || remainingAmount > 0) && (
                    <div className="rounded-md border border-amber-500/20 bg-amber-500/10 px-3 py-2 space-y-1">
                      {(paymentPartiallyReceived || paidAmount > 0) && (
                        <p className="text-amber-100">Reçu client: <span className="font-medium">{formatAmount(paidAmount)}</span></p>
                      )}
                      {remainingAmount > 0 && (
                        <p className="text-xs text-amber-200">Reste à payer: {formatAmount(remainingAmount)}</p>
                      )}
                    </div>
                  )}
                  {booking.transfer_type === 'disposition' && booking.estimated_price != null && (
                    <p className="text-[#D4AF37]">Tarif horaire réservé: {Number(booking.estimated_price).toFixed(2)}€</p>
                  )}
                  {booking.fulfilled_by_admin && (
                    <p className="text-purple-300">✓ Réalisée par admin — sans commission</p>
                  )}
                  {bookingDriverName && (
                    <p>
                      <CarSimple size={16} className="inline mr-2 text-[#D4AF37]" />
                      Chauffeur: <span className="text-[#D4AF37]">{bookingDriverName}</span>
                    </p>
                  )}
                  {booking.cancellation_reason && (
                    <p className="text-orange-300">Motif annulation: {booking.cancellation_reason}</p>
                  )}
                  {(booking.refund_amount != null || booking.refund_status || booking.stripe_refund_id || booking.refunded_at) && (
                    <div className="rounded-md border border-emerald-500/20 bg-emerald-500/10 px-3 py-2 space-y-1">
                      {booking.refund_amount != null && (
                        <p className="text-green-300">Remboursement: {Number(booking.refund_amount).toFixed(2)}€</p>
                      )}
                      {booking.refund_status && (
                        <p className="text-xs text-emerald-200">Statut: {booking.refund_status}</p>
                      )}
                      {booking.stripe_refund_id && (
                        <p className="text-xs text-emerald-200 break-all">Stripe refund ID: {booking.stripe_refund_id}</p>
                      )}
                      {booking.refunded_at && (
                        <p className="text-xs text-emerald-200">Remboursée le: {new Date(booking.refunded_at).toLocaleString('fr-FR')}</p>
                      )}
                    </div>
                  )}
                </div>
              )}

              <div className="flex gap-2 flex-wrap mt-4">
                <Link
                  to={`/${lang}/admin/bookings/${booking.id}`}
                  className="inline-flex items-center text-xs px-3 py-1.5 rounded border border-[#D4AF37] text-[#D4AF37] hover:bg-[#D4AF37]/10 transition-colors"
                >
                  🔍 Voir détail
                </Link>
                <Button
                  size="sm"
                  variant="outline"
                  className="border-[#D4AF37] text-[#D4AF37] hover:bg-[#D4AF37]/10"
                  onClick={() => openEditDialog(booking)}
                >
                  ✏️ Modifier
                </Button>
                <Button
                  size="sm"
                  variant="outline"
                  className="border-red-500/50 text-red-400 hover:bg-red-500/10"
                  onClick={() => deleteBooking(booking)}
                  disabled={deletingBookingId === booking.id}
                >
                  <Trash size={14} className="mr-1" />
                  {deletingBookingId === booking.id ? 'Suppression…' : 'Supprimer la course'}
                </Button>
                {canDownloadQuote && (
                  <Button
                    size="sm"
                    variant="outline"
                    className="border-sky-500/50 text-sky-300 hover:bg-sky-500/10"
                    onClick={() => downloadInvoicePdf(API_URL, booking.id, 'quote')}
                  >
                    <DownloadSimple size={14} className="mr-1" />Devis client
                  </Button>
                )}
                {(statusEquals(booking.status, 'ASSIGNED') || statusEquals(booking.status, 'ORDER_ISSUED')) && (
                  <Button
                    size="sm"
                    variant="outline"
                    className="border-purple-500/50 text-purple-300 hover:bg-purple-500/10"
                    onClick={() => downloadInvoicePdf(API_URL, booking.id, 'order')}
                  >
                    <DownloadSimple size={14} className="mr-1" />Bon de commande
                  </Button>
                )}
                {(statusEquals(booking.status, 'COMPLETED') || statusEquals(booking.status, 'INVOICED') || statusEquals(booking.status, 'PAID')) && (
                  <Button
                    size="sm"
                    variant="outline"
                    className="border-green-500/50 text-green-300 hover:bg-green-500/10"
                    onClick={() => downloadInvoicePdf(API_URL, booking.id, 'invoice')}
                  >
                    <DownloadSimple size={14} className="mr-1" />Facture client
                  </Button>
                )}
                {canRecordPayment && (
                  <Button
                    size="sm"
                    variant="outline"
                    className="border-emerald-500/60 text-emerald-300 hover:bg-emerald-500/10"
                    onClick={() => openPaymentDialog(booking)}
                    data-testid={`payment-received-btn-${booking.id}`}
                  >
                    <CheckCircle size={14} className="mr-1" />Paiement reçu
                  </Button>
                )}
              </div>

              <WaitingTimer waiting={booking.waiting} />
              <RouteChangeNotice change={booking.route_change} />
              {booking.fulfilled_by_admin && <ArriveButton booking={booking} onChanged={() => fetchData(filter === 'awaiting_payment')} />}
              <AdminOperationReviews booking={booking} onChanged={() => fetchData(filter === 'awaiting_payment')} />
              <ChargeDraftEditor key={`${booking.id}-${booking.route_change?.review?.reviewed_at}-${booking.waiting?.review?.reviewed_at}`} bookingId={booking.id} />
              <BookingComments bookingId={booking.id} />
            </div>
          );
          })}
        </div>
      )}

      <Dialog open={createDialogOpen} onOpenChange={handleCreateDialogOpenChange}>
        <DialogContent className="bg-[#141414] border-white/10 max-w-xl max-h-[85vh] overflow-y-auto">
          <DialogHeader>
            <DialogTitle className="text-[#D4AF37]">Créer une nouvelle course</DialogTitle>
          </DialogHeader>
          <div className="grid md:grid-cols-2 gap-4 py-2">
            <div className="md:col-span-2">
              <p className="text-sm text-[#A1A1AA] mb-2">Choisir un client existant</p>
              <Select value={selectedClientId || 'manual'} onValueChange={handleSelectedClientChange}>
                <SelectTrigger className="bg-[#1E1E1E] border-white/10">
                  <SelectValue placeholder="-- Saisir manuellement --" />
                </SelectTrigger>
                <SelectContent className="bg-[#1E1E1E] border-white/10">
                  <SelectItem value="manual">-- Saisir manuellement --</SelectItem>
                  {clients.map((client) => (
                    <SelectItem key={client.id} value={client.id}>
                      {client.name} - {client.email}
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
            </div>
            <div>
              <p className="text-sm text-[#A1A1AA] mb-2">Nom du client *</p>
              <Input value={createForm.client_name} onChange={(e) => updateCreateField('client_name', e.target.value)} className="bg-[#1E1E1E] border-white/10" />
            </div>
            <div>
              <p className="text-sm text-[#A1A1AA] mb-2">Email du client *</p>
              <Input type="email" value={createForm.client_email} onChange={(e) => updateCreateField('client_email', e.target.value)} className="bg-[#1E1E1E] border-white/10" />
            </div>
            <div>
              <p className="text-sm text-[#A1A1AA] mb-2">Téléphone du client</p>
              <Input value={createForm.client_phone} onChange={(e) => updateCreateField('client_phone', e.target.value)} className="bg-[#1E1E1E] border-white/10" />
            </div>
            <div>
              <p className="text-sm text-[#A1A1AA] mb-2">Nombre de passagers</p>
              <Select value={createForm.passenger_count} onValueChange={(value) => updateCreateField('passenger_count', value)}>
                <SelectTrigger aria-label="Nombre de passagers" className="bg-[#1E1E1E] border-white/10" data-testid="passenger-count-select">
                  <SelectValue placeholder="Choisir le nombre de passagers" />
                </SelectTrigger>
                <SelectContent className="bg-[#1E1E1E] border-white/10">
                  {Array.from({ length: 7 }, (_, index) => index + 1).map((count) => (
                    <SelectItem key={count} value={String(count)}>{count}</SelectItem>
                  ))}
                </SelectContent>
              </Select>
            </div>
            <PassengerDetails prefix="admin-passengers" total={createForm.passenger_count} childrenCount={createForm.child_count}
              infants={createForm.infant_count} babySeats={createForm.baby_seat_count} boosters={createForm.booster_seat_count}
              onChildrenChange={(value) => updateCreateField('child_count', value)}
              onInfantsChange={(value) => updateCreateField('infant_count', value)}
              onBabySeatsChange={(value) => updateCreateField('baby_seat_count', value)}
              onBoostersChange={(value) => updateCreateField('booster_seat_count', value)} />
            <div>
              <p className="text-sm text-[#A1A1AA] mb-2">Date de prise en charge *</p>
              <BookingDatePicker
                value={pickupDateObject(createForm.pickup_date)}
                onChange={(date) => updateCreateField('pickup_date', pickupDateValue(date))}
              />
            </div>
            <div className="md:col-span-2">
              <ReservationLocationFields form={createForm} map={createMap} idPrefix="admin-create" />
            </div>
            <div>
              <p className="text-sm text-[#A1A1AA] mb-2">Heure de prise en charge *</p>
              <BookingTimePicker
                value={createForm.pickup_time}
                onChange={(value) => updateCreateField('pickup_time', value)}
              />
            </div>
            <div>
              <p className="text-sm text-[#A1A1AA] mb-2">Type de transfert *</p>
              <Select value={createForm.transfer_type} onValueChange={(v) => updateCreateField('transfer_type', v)}>
                <SelectTrigger className="bg-[#1E1E1E] border-white/10">
                  <SelectValue />
                </SelectTrigger>
                <SelectContent className="bg-[#1E1E1E] border-white/10">
                  <SelectItem value="simple">Sens unique</SelectItem>
                  <SelectItem value="retour">Aller-retour</SelectItem>
                  <SelectItem value="disposition">Mise à disposition</SelectItem>
                </SelectContent>
              </Select>
            </div>
            {createForm.transfer_type === 'disposition' && (
              <div>
                <p className="text-sm text-[#A1A1AA] mb-2">Nombre d'heures</p>
                <Input
                  type="number"
                  min="1"
                  step="0.5"
                  value={createForm.disposition_hours}
                  onChange={(e) => updateCreateField('disposition_hours', e.target.value)}
                  placeholder="Ex: 4"
                  className="bg-[#1E1E1E] border-white/10"
                />
              </div>
            )}
            <div>
              <p className="text-sm text-[#A1A1AA] mb-2">Gamme de véhicule</p>
              <Select value={createForm.vehicle_category_id || 'none'} onValueChange={(v) => updateCreateField('vehicle_category_id', v === 'none' ? '' : v)}>
                <SelectTrigger className="bg-[#1E1E1E] border-white/10">
                  <SelectValue placeholder="Choisir une gamme" />
                </SelectTrigger>
                <SelectContent className="bg-[#1E1E1E] border-white/10">
                  <SelectItem value="none">Aucune</SelectItem>
                  {vehicleCategories.map((category) => (
                    <SelectItem key={category.id} value={category.id}>
                      {getCategoryDisplayName(category.name)} - dès {Number(category.min_fare || 0).toFixed(2)}€
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
              {selectedCreateCategory && (
                <div className="mt-3 flex items-center gap-3 rounded-lg border border-[#D4AF37]/20 bg-[#141414] p-3">
                  <img
                    src={getVehicleCategoryImageUrl(selectedCreateCategory.name, selectedCreateCategory.image_url)}
                    alt={getCategoryDisplayName(selectedCreateCategory.name)}
                    className="h-14 w-20 rounded-md object-cover"
                  />
                  <div className="text-sm">
                    <p className="font-medium text-white">{selectedCreateCategoryPresentation?.displayName || getCategoryDisplayName(selectedCreateCategory.name)}</p>
                    <p className="text-[#A1A1AA]">
                      Dès {Number(selectedCreateCategory.min_fare || 0).toFixed(2)}€ · {Number(selectedCreateCategory.price_per_km || 0).toFixed(2)}€/km
                    </p>
                  </div>
                </div>
              )}
            </div>
            <div>
              <p className="text-sm text-[#A1A1AA] mb-2">Prix estimé (€)</p>
              <Input type="number" min="0" step="0.01" value={createForm.estimated_price} onChange={(e) => updateCreateField('estimated_price', e.target.value)} className="bg-[#1E1E1E] border-white/10" />
            </div>
            <div>
              <p className="text-sm text-[#A1A1AA] mb-2">Distance (km) — calculée automatiquement</p>
              <Input
                type="number" min="0" step="0.1"
                value={createForm.distance_km}
                readOnly={Boolean(createMap.route) || createMap.loading}
                onChange={(e) => updateCreateField('distance_km', e.target.value)}
                placeholder="Calculée automatiquement"
                className="bg-[#1E1E1E] border-white/10"
              />
            </div>
            <div className="md:col-span-2">
              <p className="text-sm text-[#A1A1AA] mb-2">Déclenchement du paiement</p>
              <Select value={createForm.payment_mode} onValueChange={(v) => updateCreateField('payment_mode', v)}>
                <SelectTrigger className="bg-[#1E1E1E] border-white/10">
                  <SelectValue />
                </SelectTrigger>
                <SelectContent className="bg-[#1E1E1E] border-white/10">
                  <SelectItem value="deferred">Paiement différé (sans règlement immédiat)</SelectItem>
                  <SelectItem value="immediate">Paiement immédiat (lien envoyé au client)</SelectItem>
                </SelectContent>
              </Select>
              {createForm.payment_mode === 'immediate' && (
                <p className="mt-1 text-xs text-yellow-400">Un email avec le récapitulatif de la course sera envoyé au client. S'il n'a pas encore de compte, il recevra également une invitation à s'inscrire.</p>
              )}
              {createForm.payment_mode === 'deferred' && (
                <p className="mt-1 text-xs text-[#A1A1AA]">La course sera créée sans paiement obligatoire. Le client pourra la consulter dans son espace s'il a un compte.</p>
              )}
            </div>
            <div>
              <p className="text-sm text-[#A1A1AA] mb-2">Mode de paiement</p>
              <Select value={createForm.payment_method || 'unspecified'} onValueChange={(value) => updateCreateField('payment_method', value === 'unspecified' ? '' : value)}>
                <SelectTrigger className="bg-[#1E1E1E] border-white/10">
                  <SelectValue placeholder="Choisir un mode" />
                </SelectTrigger>
                <SelectContent className="bg-[#1E1E1E] border-white/10">
                  <SelectItem value="unspecified">Non renseigné</SelectItem>
                  {PAYMENT_METHOD_OPTIONS.map((option) => (
                    <SelectItem key={option.value} value={option.value}>{option.label}</SelectItem>
                  ))}
                </SelectContent>
              </Select>
            </div>
            <div>
              <p className="text-sm text-[#A1A1AA] mb-2">Statut de paiement</p>
              <Select value={createForm.payment_status} onValueChange={(value) => updateCreateField('payment_status', value)}>
                <SelectTrigger className="bg-[#1E1E1E] border-white/10">
                  <SelectValue />
                </SelectTrigger>
                <SelectContent className="bg-[#1E1E1E] border-white/10">
                  {editPaymentStatusOptions.map((option) => (
                    <SelectItem key={option.value} value={option.value}>{option.label}</SelectItem>
                  ))}
                </SelectContent>
              </Select>
            </div>
            <div className="md:col-span-2">
              <p className="text-sm text-[#A1A1AA] mb-2">Notes</p>
              <textarea
                value={createForm.notes}
                onChange={(e) => updateCreateField('notes', e.target.value)}
                rows={3}
                className="w-full rounded-md bg-[#1E1E1E] border border-white/10 px-3 py-2 text-sm focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#D4AF37]"
              />
            </div>
          </div>
          <Button
            onClick={handleCreateBooking}
            disabled={creating || !canCreateBooking}
            className="w-full bg-[#D4AF37] hover:bg-[#F0C74A] text-[#0A0A0A]"
          >
            {creating ? 'Création...' : 'Créer la course'}
          </Button>
          {error && <p role="alert" className="text-sm text-red-400">{error}</p>}
        </DialogContent>
      </Dialog>

      <Dialog open={assignDialogOpen} onOpenChange={setAssignDialogOpen}>
        <DialogContent className="bg-[#141414] border-white/10">
          <DialogHeader>
            <DialogTitle className="text-[#D4AF37]">{canReplaceDriver(selectedBooking) ? 'Remplacer le chauffeur' : 'Assigner un chauffeur'}</DialogTitle>
          </DialogHeader>
          <div className="space-y-4 py-4">
            <p className="text-sm text-[#A1A1AA]">Course: {selectedBooking?.pickup_address} → {selectedBooking?.dropoff_address}</p>
            {canReplaceDriver(selectedBooking) && (
              <p className="text-sm text-[#A1A1AA]">Chauffeur actuel : {selectedBooking.driver_display_name || selectedBooking.driver_name || '—'}</p>
            )}
            {selectedBooking && !drivers.some((d) => d.is_available && d.id !== selectedBooking.driver_id) && (
              <p role="status" className="text-sm text-amber-200">Aucun autre chauffeur disponible.</p>
            )}
            <Select value={selectedDriver} onValueChange={setSelectedDriver}>
              <SelectTrigger className="bg-[#1E1E1E] border-white/10">
                <SelectValue placeholder="Choisir un chauffeur" />
              </SelectTrigger>
              <SelectContent className="bg-[#1E1E1E] border-white/10">
                {drivers.filter((d) => d.is_available && d.id !== selectedBooking?.driver_id).map((d) => (
                  <SelectItem key={d.id} value={d.id}>{d.name} - {d.vehicle_model}</SelectItem>
                ))}
              </SelectContent>
            </Select>
            {selectedDriver && (
              <p className="text-sm text-[#A1A1AA]">
                Chauffeur sélectionné : <span className="text-[#D4AF37]">{drivers.find((d) => d.id === selectedDriver)?.name || '—'}</span>
              </p>
            )}
            <Button onClick={assignDriver} disabled={!selectedDriver || assigning} className="w-full bg-[#D4AF37] hover:bg-[#F0C74A] text-[#0A0A0A]">
              {assigning ? 'Assignation...' : 'Confirmer'}
            </Button>
          </div>
        </DialogContent>
      </Dialog>

      <Dialog open={cancellationDialogOpen} onOpenChange={setCancellationDialogOpen}>
        <DialogContent className="bg-[#141414] border-white/10">
          <DialogHeader>
            <DialogTitle className="text-[#D4AF37]">
              {cancellationAction === 'approve' ? 'Approuver annulation' : 'Refuser annulation'}
            </DialogTitle>
          </DialogHeader>
          <div className="space-y-4 py-4">
            <p className="text-sm text-[#A1A1AA]">Client: {selectedBooking?.client_name}</p>
            {cancellationAction === 'approve' && <label className="block text-sm text-amber-200">
              <input type="checkbox" checked={retainSupplementary} onChange={(event) => setRetainSupplementary(event.target.checked)} />
              {' '}Maintenir explicitement les factures complémentaires malgré l’annulation. Sinon, émettre leurs avoirs avant de confirmer. Le remboursement ci-dessous concerne uniquement la course initiale.
            </label>}
            {cancellationAction === 'approve'
              && ['paid', 'partially_paid'].includes(selectedBooking?.payment_status)
              && selectedBooking?.stripe_payment_intent_id && (
              <div>
                <p className="text-sm text-[#A1A1AA] mb-2">Montant remboursé (€)</p>
                <p className="text-xs text-[#71717A] mb-2">Laisser vide pour rembourser la totalité.</p>
                <Input
                  type="number"
                  min="0"
                  step="0.01"
                  value={refundAmount}
                  onChange={(e) => setRefundAmount(e.target.value)}
                  className="bg-[#1E1E1E] border-white/10"
                  placeholder="Ex: 25.00"
                />
              </div>
            )}
            <Button onClick={handleCancellationDecision} className="w-full bg-[#D4AF37] hover:bg-[#F0C74A] text-[#0A0A0A]">
              Confirmer
            </Button>
          </div>
        </DialogContent>
      </Dialog>

      <Dialog open={adminCancelDialogOpen} onOpenChange={setAdminCancelDialogOpen}>
        <DialogContent className="bg-[#141414] border-white/10">
          <DialogHeader>
            <DialogTitle className="text-[#D4AF37]">Annuler la course</DialogTitle>
          </DialogHeader>
          <div className="space-y-4 py-4">
            <p className="text-sm text-[#FAFAFA]">
              Cette course sera définitivement annulée. Le client sera notifié.
            </p>
            <label className="block text-sm text-amber-200">
              <input type="checkbox" checked={retainSupplementary} onChange={(event) => setRetainSupplementary(event.target.checked)} />
              {' '}Maintenir explicitement les factures complémentaires malgré l’annulation. Sinon, émettre leurs avoirs avant de confirmer. Le remboursement de course ne rembourse pas les compléments.
            </label>
            <p className="text-sm text-[#A1A1AA]">
              Client: {bookingToAdminCancel?.client_name}
            </p>
            <p className="text-sm text-[#A1A1AA]">
              Trajet: {bookingToAdminCancel?.pickup_address} → {bookingToAdminCancel?.dropoff_address}
            </p>
            <div>
              <p className="text-sm text-[#A1A1AA] mb-2">Motif d'annulation (optionnel)</p>
              <Input
                value={adminCancelReason}
                onChange={(e) => setAdminCancelReason(e.target.value)}
                className="bg-[#1E1E1E] border-white/10"
                placeholder="Ex: manque de chauffeurs disponibles"
              />
            </div>
            {['paid', 'partially_paid'].includes(bookingToAdminCancel?.payment_status)
              && bookingToAdminCancel?.stripe_payment_intent_id && (
              <div>
                <p className="text-sm text-[#A1A1AA] mb-2">Montant remboursé (€)</p>
                <p className="text-xs text-[#71717A] mb-2">Laisser vide pour rembourser la totalité.</p>
                <Input
                  type="number"
                  min="0"
                  step="0.01"
                  value={adminCancelRefundAmount}
                  onChange={(e) => setAdminCancelRefundAmount(e.target.value)}
                  className="bg-[#1E1E1E] border-white/10"
                  placeholder="Ex: 25.00"
                />
              </div>
            )}
            <Button
              onClick={handleAdminCancellation}
              className="w-full bg-red-600 hover:bg-red-700 text-white"
            >
              Confirmer l'annulation
            </Button>
          </div>
        </DialogContent>
      </Dialog>

      <Dialog open={paymentDialogOpen} onOpenChange={(open) => {
        setPaymentDialogOpen(open);
        if (!open) {
          setBookingToRecordPayment(null);
          setReceivedAmount('');
          setPaymentNote('');
        }
      }}>
        <DialogContent className="bg-[#141414] border-white/10 max-w-lg">
          <DialogHeader>
            <DialogTitle className="text-[#D4AF37]">Enregistrer un paiement reçu</DialogTitle>
          </DialogHeader>
          <div className="space-y-4 py-4">
            <p className="text-sm text-[#A1A1AA]">
              Client: <span className="text-white">{bookingToRecordPayment?.client_name}</span>
            </p>
            <p className="text-sm text-[#A1A1AA]">
              Trajet: {bookingToRecordPayment?.pickup_address} → {bookingToRecordPayment?.dropoff_address}
            </p>
            <div className="rounded-lg border border-white/10 bg-[#1E1E1E] px-4 py-3 text-sm space-y-1">
              <p className="text-[#A1A1AA]">Facture client: <span className="text-[#D4AF37] font-medium">{formatAmount(bookingToRecordPayment?.estimated_price)}</span></p>
              <p className="text-[#A1A1AA]">Déjà reçu: <span className="text-white">{formatAmount(bookingToRecordPayment?.paid_amount)}</span></p>
              <p className="text-[#A1A1AA]">Solde restant: <span className="text-amber-200">{formatAmount(bookingToRecordPayment?.remaining_amount)}</span></p>
            </div>
            <div>
              <p className="text-sm text-[#A1A1AA] mb-2">Montant reçu (€)</p>
              <Input
                type="number"
                min="0.01"
                step="0.01"
                value={receivedAmount}
                onChange={(e) => setReceivedAmount(e.target.value)}
                className="bg-[#1E1E1E] border-white/10"
                placeholder="Ex: 50.00"
              />
            </div>
            <div>
              <p className="text-sm text-[#A1A1AA] mb-2">Note (optionnelle)</p>
              <Textarea
                value={paymentNote}
                onChange={(e) => setPaymentNote(e.target.value)}
                rows={3}
                className="bg-[#1E1E1E] border-white/10"
                placeholder="Ex: acompte réglé par virement"
              />
            </div>
            <Button
              onClick={handleRecordPayment}
              disabled={paymentSubmitting || !receivedAmount}
              className="w-full bg-emerald-600 hover:bg-emerald-700 text-white"
            >
              {paymentSubmitting ? 'Enregistrement...' : 'Confirmer le paiement reçu'}
            </Button>
          </div>
        </DialogContent>
      </Dialog>

      <Dialog open={editDialogOpen} onOpenChange={setEditDialogOpen}>
        <DialogContent className="bg-[#141414] border-white/10 max-w-lg max-h-[85vh] overflow-y-auto">
          <DialogHeader>
            <DialogTitle className="text-[#D4AF37]">Modifier la réservation</DialogTitle>
          </DialogHeader>
          <div className="space-y-4 py-4">
            <ReservationLocationFields form={editForm} map={editMap} idPrefix="admin-edit" />
            <div className="grid grid-cols-2 gap-4">
              <div>
                <p className="text-sm text-[#A1A1AA] mb-2">Date</p>
                <BookingDatePicker
                  value={pickupDateObject(editForm.pickup_date)}
                  onChange={(date) => setEditForm({ ...editForm, pickup_date: pickupDateValue(date) })}
                />
              </div>
              <div>
                <p className="text-sm text-[#A1A1AA] mb-2">Heure</p>
                <BookingTimePicker
                  value={editForm.pickup_time}
                  onChange={(pickupTime) => setEditForm({ ...editForm, pickup_time: pickupTime })}
                />
              </div>
            </div>
            <div>
              <p className="text-sm text-[#A1A1AA] mb-2">Notes</p>
              <Input value={editForm.notes || ''} onChange={(e) => setEditForm({ ...editForm, notes: e.target.value })} className="bg-[#1E1E1E] border-white/10" />
            </div>
            <div>
              <p className="text-sm text-[#A1A1AA] mb-2">Prix estimé (€)</p>
              <Input type="number" min="0" step="0.01" value={editForm.estimated_price || ''} onChange={(e) => setEditForm({ ...editForm, estimated_price: e.target.value })} className="bg-[#1E1E1E] border-white/10" />
            </div>
            <div>
              <p className="text-sm text-[#A1A1AA] mb-2">Mode de paiement</p>
              <Select value={editForm.payment_method || 'unspecified'} onValueChange={(value) => setEditForm({ ...editForm, payment_method: value === 'unspecified' ? '' : value })}>
                <SelectTrigger className="bg-[#1E1E1E] border-white/10">
                  <SelectValue placeholder="Choisir un mode" />
                </SelectTrigger>
                <SelectContent className="bg-[#1E1E1E] border-white/10">
                  <SelectItem value="unspecified">Non renseigné</SelectItem>
                  {PAYMENT_METHOD_OPTIONS.map((option) => (
                    <SelectItem key={option.value} value={option.value}>{option.label}</SelectItem>
                  ))}
                </SelectContent>
              </Select>
            </div>
            <div>
              <p className="text-sm text-[#A1A1AA] mb-2">Statut de paiement</p>
              <Select value={editForm.payment_status || 'pending'} onValueChange={(value) => setEditForm({ ...editForm, payment_status: value })}>
                <SelectTrigger className="bg-[#1E1E1E] border-white/10">
                  <SelectValue />
                </SelectTrigger>
                <SelectContent className="bg-[#1E1E1E] border-white/10">
                  {PAYMENT_STATUS_OPTIONS.map((option) => (
                    <SelectItem key={option.value} value={option.value}>{option.label}</SelectItem>
                  ))}
                </SelectContent>
              </Select>
            </div>
            {error && <p className="text-sm text-red-400">{error}</p>}
            <Button onClick={handleEditSubmit} disabled={editSubmitting || !editMap.valid} className="w-full bg-[#D4AF37] hover:bg-[#F0C74A] text-[#0A0A0A]">
              {editSubmitting ? 'Enregistrement...' : 'Enregistrer les modifications'}
            </Button>
          </div>
        </DialogContent>
      </Dialog>

      {/* Assign self with vehicle selection dialog */}
      <Dialog open={assignSelfDialogOpen} onOpenChange={(o) => { setAssignSelfDialogOpen(o); if (!o) { setBookingToAssignSelf(null); setSelectedFleetVehicle(''); setAssignSelfDriverName(''); } }}>
        <DialogContent className="bg-[#141414] border-white/10 text-white">
          <DialogHeader>
            <DialogTitle className="text-[#D4AF37]">Affecter à l'admin</DialogTitle>
          </DialogHeader>
          <div className="space-y-4 py-2">
            <p className="text-sm text-[#A1A1AA]">
              Course : {bookingToAssignSelf?.pickup_address} → {bookingToAssignSelf?.dropoff_address}
            </p>
            {adminFleet.length > 0 ? (
              <div>
                <p className="text-sm text-[#A1A1AA] mb-2">Choisir un véhicule de la flotte (optionnel)</p>
                <Select value={selectedFleetVehicle || 'none'} onValueChange={(v) => setSelectedFleetVehicle(v === 'none' ? '' : v)}>
                  <SelectTrigger className="bg-[#1E1E1E] border-white/10">
                    <SelectValue placeholder="Aucun véhicule sélectionné" />
                  </SelectTrigger>
                  <SelectContent className="bg-[#1E1E1E] border-white/10">
                    <SelectItem value="none">Aucun véhicule</SelectItem>
                    {adminFleet.filter((v) => v.is_active).map((v) => (
                      <SelectItem key={v.id} value={v.id}>
                        {v.brand} {v.model} — {v.plate}
                      </SelectItem>
                    ))}
                  </SelectContent>
                </Select>
              </div>
            ) : (
              <p className="text-sm text-[#A1A1AA]">Aucun véhicule dans la flotte admin.</p>
            )}
            <div>
              <label htmlFor="assign-self-driver-name" className="text-sm text-[#A1A1AA] mb-2 block">Nom du chauffeur affiché au client</label>
              <Input
                id="assign-self-driver-name"
                value={assignSelfDriverName}
                onChange={(e) => setAssignSelfDriverName(e.target.value)}
                className="bg-[#1E1E1E] border-white/10"
                placeholder="Ex: Oumar Bah"
              />
            </div>
            {error && <p className="text-sm text-red-400">{error}</p>}
            <Button
              onClick={assignSelf}
              disabled={assigningSelf}
              className="w-full bg-[#D4AF37] hover:bg-[#F0C74A] text-[#0A0A0A] font-semibold"
            >
              {assigningSelf ? 'Affectation...' : 'Confirmer l\'affectation'}
            </Button>
          </div>
        </DialogContent>
      </Dialog>
    </div>
  );
};

export default AdminBookings;
