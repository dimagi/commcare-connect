import json
from datetime import date
from decimal import Decimal
from operator import attrgetter

from crispy_forms.helper import FormHelper
from crispy_forms.layout import Div, Field, Layout, Row
from django import forms
from django.contrib.postgres.forms import SimpleArrayField
from django.db import transaction
from django.db.models import Sum
from django.forms import BaseInlineFormSet, inlineformset_factory
from django.utils.text import capfirst
from django.utils.timezone import now
from django.utils.translation import gettext_lazy as _

from commcare_connect.opportunity.forms import CHECKBOX_CLASS
from commcare_connect.opportunity.models import Country, Currency
from commcare_connect.organization.models import Organization
from commcare_connect.program.models import Program
from commcare_connect.solicitation.models import (
    Solicitation,
    SolicitationApplicationAnswer,
    SolicitationEvaluationCriterion,
    SolicitationInvitation,
    SolicitationQuestion,
    SolicitationReviewer,
)
from commcare_connect.utils.forms import DATE_INPUT

# Deadlines are whole hours. Browsers count `step` from the field's rendered value unless `min` is set, so
# the whole-hour `min` anchors validation to :00. The picker still starts from the current time's minutes,
# so the Alpine handler resets them to :00 on every change.
SNAP_TO_WHOLE_HOUR = "$el.value && ($el.value = $el.value.slice(0, 14) + '00')"
DATETIME_INPUT = forms.DateTimeInput(
    format="%Y-%m-%dT%H:%M",
    attrs={
        "type": "datetime-local",
        "step": "3600",
        "min": "1970-01-01T00:00",
        "x-data": "",
        "@input": SNAP_TO_WHOLE_HOUR,
    },
)

TOGGLE_WRAPPER_CLASS = (
    "bg-slate-100 flex flex-wrap items-center justify-between p-4 rounded-lg "
    "[&>label]:mb-0 [&>small]:basis-full [&>small]:mt-1"
)
SEARCHABLE_SELECT = forms.Select(attrs={"data-tomselect": "1", "data-tomselect:no-remove-button": "1"})
# Clearing the search after each pick lets a PM type the next one straight away.
SEARCHABLE_MULTI_SELECT = forms.SelectMultiple(
    attrs={"data-tomselect": "1", "data-tomselect:settings": json.dumps({"clearAfterSelect": True})}
)
# Alpine handler on the program select: sets the delivery type select to the picked program's delivery type.
FILL_DELIVERY_TYPE_FROM_PROGRAM = (
    "$el.value && $refs.deliveryType.tomselect.setValue(JSON.parse($el.dataset.deliveryTypes)[$el.value])"
)

# A draft may leave these empty; publishing needs them, so an active solicitation keeps them required.
PUBLISH_REQUIRED_FIELDS = ("description", "contact_email", "country")


class HiddenDeleteInlineFormSet(BaseInlineFormSet):
    # A row's remove button sets Alpine's `removed`, which marks the row for deletion here.
    deletion_widget = forms.HiddenInput(attrs={":value": "removed ? 'on' : ''"})


class BaseQuestionInlineFormSet(HiddenDeleteInlineFormSet):
    def get_form_kwargs(self, index):
        return {"criteria": self.instance.criteria.order_by("pk")}


class SolicitationForm(forms.ModelForm):
    currency = forms.ModelChoiceField(
        label=_("Currency"),
        queryset=Currency.objects.order_by("code"),
        empty_label=_("Select a currency"),
        widget=SEARCHABLE_SELECT,
    )
    country = forms.ModelChoiceField(
        label=_("Country"),
        queryset=Country.objects.order_by("name"),
        empty_label=_("Select a country"),
        widget=SEARCHABLE_SELECT,
    )

    class Meta:
        model = Solicitation
        fields = [
            "title",
            "type",
            "description",
            "budget_min",
            "budget_max",
            "currency",
            "country",
            "delivery_type",
            "expected_start_date",
            "expected_end_date",
            "application_deadline",
            "estimated_scale",
            "contact_email",
            "program",
            "public",
            "hide_scores_until_submit",
        ]
        labels = {
            "title": _("Title"),
            "type": _("Type"),
            "description": _("Scope of work"),
            "budget_min": _("Minimum budget"),
            "budget_max": _("Maximum budget"),
            "delivery_type": _("Delivery type"),
            "expected_start_date": _("Expected start date"),
            "expected_end_date": _("Expected end date"),
            "application_deadline": _("Application deadline"),
            "estimated_scale": _("Estimated scale"),
            "contact_email": _("Contact email"),
            "program": _("Program"),
            "public": _("Public"),
            "hide_scores_until_submit": _("Hide scores until submit"),
        }
        help_texts = {
            "application_deadline": _("Time is in UTC."),
            "public": _("Any organization can apply. When off, invite only."),
        }
        widgets = {
            "expected_start_date": DATE_INPUT,
            "expected_end_date": DATE_INPUT,
            "application_deadline": DATETIME_INPUT,
            "program": SEARCHABLE_SELECT,
            "delivery_type": SEARCHABLE_SELECT,
        }

    def __init__(self, *args, organization, user, **kwargs):
        super().__init__(*args, **kwargs)
        self.organization = organization
        self.user = user
        programs = Program.objects.filter(organization=organization).order_by("name")
        self.fields["program"].queryset = programs
        # Program.__str__ is its slug; PMs pick programs by name.
        self.fields["program"].label_from_instance = attrgetter("name")
        if self.instance.status == Solicitation.Status.DRAFT:
            for name in PUBLISH_REQUIRED_FIELDS:
                self.fields[name].required = False
        self.helper = FormHelper()
        self.helper.form_tag = False
        self.helper.layout = Layout(
            Row("title", "type", css_class="grid grid-cols-2 gap-2"),
            "description",
            Row("budget_min", "budget_max", "currency", css_class="grid grid-cols-3 gap-2"),
            Row("country", "estimated_scale", "contact_email", css_class="grid grid-cols-3 gap-2"),
            Row(
                "expected_start_date", "expected_end_date", "application_deadline", css_class="grid grid-cols-3 gap-2"
            ),
            # Picking a program fills in its delivery type; the PM can still change it afterwards.
            Row(
                Field(
                    "program",
                    data_delivery_types=json.dumps(dict(programs.values_list("pk", "delivery_type_id"))),
                    **{"@change": FILL_DELIVERY_TYPE_FROM_PROGRAM},
                ),
                Field("delivery_type", x_ref="deliveryType"),
                css_class="grid grid-cols-2 gap-2",
                x_data="",
            ),
            Row(
                Field("public", css_class=CHECKBOX_CLASS, wrapper_class=TOGGLE_WRAPPER_CLASS),
                Field("hide_scores_until_submit", css_class=CHECKBOX_CLASS, wrapper_class=TOGGLE_WRAPPER_CLASS),
                css_class="grid grid-cols-2 gap-2",
            ),
        )

    def clean(self):
        cleaned_data = super().clean()
        self._validate_budget(cleaned_data)
        self._validate_dates(cleaned_data)
        self._validate_deadline(cleaned_data)
        return cleaned_data

    def _validate_budget(self, cleaned_data):
        budget_min = cleaned_data.get("budget_min")
        budget_max = cleaned_data.get("budget_max")
        if budget_min is not None and budget_max is not None and budget_max < budget_min:
            self.add_error("budget_max", _("Maximum budget must not be less than the minimum."))

    def _validate_dates(self, cleaned_data):
        start_date = cleaned_data.get("expected_start_date")
        end_date = cleaned_data.get("expected_end_date")
        if start_date and end_date and end_date <= start_date:
            self.add_error("expected_end_date", _("End date must be after the start date."))

    def _validate_deadline(self, cleaned_data):
        deadline = cleaned_data.get("application_deadline")
        if not deadline or not self.instance.is_open:
            return
        # clean() runs before the instance is updated, so it still holds the stored deadline. The input
        # only has minute precision, so seconds are dropped to let an unchanged deadline through.
        if deadline < self.instance.application_deadline.replace(second=0, microsecond=0):
            self.add_error("application_deadline", _("A published deadline can only be extended."))

    def save(self, commit=True):
        if not self.instance.pk:
            self.instance.organization = self.organization
            self.instance.created_by = self.user.email
        self.instance.modified_by = self.user.email
        return super().save(commit=commit)


class FormsetRowForm(forms.ModelForm):
    """A formset row rendered with {% crispy %} inside the page's form.

    The formset adds the id and DELETE fields after __init__, so they're kept as unmentioned hidden fields.
    """

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.helper = FormHelper(self)
        self.helper.form_tag = False
        self.helper.render_hidden_fields = True


class CriterionForm(FormsetRowForm):
    # Bounded so out-of-range weights can't offset each other into a 100% total.
    weight = forms.DecimalField(label=_("Weight (%)"), max_digits=5, decimal_places=2, min_value=0, max_value=100)

    class Meta:
        model = SolicitationEvaluationCriterion
        fields = ["label", "weight", "description"]
        labels = {"label": _("Label"), "description": _("Reviewer guidance")}
        widgets = {"description": forms.Textarea(attrs={"rows": 4})}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.helper["description"].wrap(Field, wrapper_class="col-span-2")


class QuestionForm(FormsetRowForm):
    choice_options = SimpleArrayField(
        forms.CharField(required=False),
        label=_("Choice options"),
        delimiter="\n",
        required=False,
        widget=forms.Textarea(attrs={"rows": 2}),
        help_text=_("One option per line. Only used by choice questions."),
    )

    class Meta:
        model = SolicitationQuestion
        fields = ["text", "help_text", "question_type", "choice_options", "required", "criterion"]
        labels = {
            "text": _("Text"),
            "help_text": _("Help text"),
            "question_type": _("Question type"),
            "required": _("Required"),
            "criterion": _("Criterion"),
        }
        widgets = {
            "text": forms.Textarea(attrs={"rows": 2}),
            "help_text": forms.Textarea(attrs={"rows": 2}),
            "criterion": SEARCHABLE_SELECT,
        }

    def __init__(self, *args, criteria, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["criterion"].queryset = criteria
        self.helper.layout = Layout(
            "text",
            "help_text",
            # Choice options only apply to choice questions, so they show only when that type is picked.
            # `contents` keeps both fields in the row's grid.
            Div(
                Field("question_type", x_model="questionType"),
                Div("choice_options", x_show="questionType === 'choice'"),
                css_class="contents",
                x_data=json.dumps({"questionType": self["question_type"].value() or ""}),
            ),
            Field("required", css_class=CHECKBOX_CLASS, wrapper_class=TOGGLE_WRAPPER_CLASS),
            "criterion",
        )

    def clean_choice_options(self):
        # Blank lines, including the trailing newline a textarea often submits, aren't options.
        return [option for option in self.cleaned_data["choice_options"] if option]

    def clean(self):
        cleaned_data = super().clean()
        if cleaned_data.get("question_type") == SolicitationQuestion.QuestionType.CHOICE:
            if not cleaned_data.get("choice_options"):
                self.add_error("choice_options", _("Choice questions need at least one option."))
        else:
            cleaned_data["choice_options"] = None
        return cleaned_data


CriterionInlineFormSet = inlineformset_factory(
    Solicitation, SolicitationEvaluationCriterion, form=CriterionForm, formset=HiddenDeleteInlineFormSet, extra=0
)
QuestionInlineFormSet = inlineformset_factory(
    Solicitation, SolicitationQuestion, form=QuestionForm, formset=BaseQuestionInlineFormSet, extra=0
)


class SolicitationPublishForm(forms.ModelForm):
    """Publishes the solicitation now or, with Schedule on, schedules it to go live at the go-live date."""

    schedule = forms.BooleanField(
        label=_("Schedule"),
        required=False,
        help_text=_("Go live automatically at a set time instead of now."),
    )

    class Meta:
        model = Solicitation
        fields = ["go_live_date"]
        labels = {"go_live_date": _("Go-live date")}
        help_texts = {"go_live_date": _("Time is in UTC.")}
        widgets = {"go_live_date": DATETIME_INPUT}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["schedule"].initial = self.instance.go_live_date is not None
        self.helper = FormHelper()
        self.helper.form_tag = False
        # `schedule` is the template's Alpine state: it shows the go-live date and names the submit button.
        self.helper.layout = Layout(
            Field("schedule", css_class=CHECKBOX_CLASS, wrapper_class=TOGGLE_WRAPPER_CLASS, x_model="schedule"),
            Div("go_live_date", x_show="schedule"),
        )

    def clean(self):
        cleaned_data = super().clean()
        # Checked here, while the solicitation still holds its saved status and go-live date.
        if not self.instance.is_publishable or publish_errors(self.instance):
            raise forms.ValidationError(_("Fix the problems listed above before publishing."))
        if not cleaned_data.get("schedule"):
            # Publishing now, so a date left in the hidden field doesn't apply.
            cleaned_data["go_live_date"] = None
            return cleaned_data
        go_live_date = cleaned_data.get("go_live_date")
        if go_live_date is None:
            if "go_live_date" not in self.errors:
                self.add_error("go_live_date", _("Pick when the solicitation goes live."))
        elif go_live_date <= now():
            self.add_error("go_live_date", _("The go-live date must be in the future."))
        # The deadline isn't on this form, so the instance still holds the saved one.
        elif go_live_date >= self.instance.application_deadline:
            self.add_error("go_live_date", _("The go-live date must be before the application deadline."))
        return cleaned_data


def publish_errors(solicitation):
    """What stops the solicitation from being published, keyed by the step that fixes it."""
    errors = {}
    details = [
        _("%(field)s is required.") % {"field": capfirst(SolicitationForm.base_fields[name].label)}
        for name in PUBLISH_REQUIRED_FIELDS
        if not solicitation.serializable_value(name)
    ]
    if solicitation.application_deadline <= now():
        details.append(_("The application deadline must be in the future."))
    if details:
        errors["details"] = details
    total = solicitation.criteria.aggregate(total=Sum("weight"))["total"] or 0
    if total != 100:
        errors["criteria"] = [_("Criteria weights must total 100%% (currently %(total)s%%).") % {"total": total}]
    return errors


class SolicitationClosureForm(forms.ModelForm):
    """The reason a PM gives for closing a solicitation early or cancelling it."""

    # Blank is allowed on the model only because a solicitation closed by its deadline has no reason;
    # a PM closing or cancelling one must give one.
    closure_reason = forms.CharField(label=_("Reason"), max_length=150, widget=forms.Textarea(attrs={"rows": 4}))

    class Meta:
        model = Solicitation
        fields = ["closure_reason"]


class SolicitationInvitationForm(forms.Form):
    organizations = forms.ModelMultipleChoiceField(
        label=_("Organizations"), queryset=None, widget=SEARCHABLE_MULTI_SELECT
    )

    def __init__(self, *args, solicitation, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["organizations"].queryset = (
            Organization.objects.exclude(pk=solicitation.organization_id)
            .exclude(solicitation_invitations__solicitation=solicitation)
            .order_by("name")
        )
        # Organization.__str__ is its slug; PMs pick organizations by name.
        self.fields["organizations"].label_from_instance = attrgetter("name")

    def new_participants(self):
        return [SolicitationInvitation(organization=org) for org in self.cleaned_data["organizations"]]


class SolicitationReviewerForm(forms.Form):
    users = forms.ModelMultipleChoiceField(label=_("Members"), queryset=None, widget=SEARCHABLE_MULTI_SELECT)
    role = forms.ChoiceField(
        label=_("Role"),
        choices=SolicitationReviewer.Role.choices,
        help_text=_("Reviewers score applications; observers can only read the scores."),
    )

    def __init__(self, *args, solicitation, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["users"].queryset = solicitation.organization.members.exclude(
            solicitationreviewer__solicitation=solicitation
        ).order_by("name", "email")
        # User.__str__ is the email alone; PMs pick colleagues by name.
        self.fields["users"].label_from_instance = member_label

    def new_participants(self):
        role = self.cleaned_data["role"]
        return [SolicitationReviewer(user=user, role=role) for user in self.cleaned_data["users"]]


def member_label(user):
    return f"{user.name} ({user.email})" if user.name else user.email


class SelectedParticipantsForm(forms.Form):
    """The participants a PM selected to remove. The view sets which ones can be picked."""

    ids = forms.ModelMultipleChoiceField(queryset=None)


class SelectedApplicationsForm(forms.Form):
    ids = forms.ModelMultipleChoiceField(queryset=None)


MAX_ANSWER_FILE_SIZE_MB = 25


class ApplicationAnswersForm(forms.Form):
    """One field per question on the solicitation, filled in from the application's saved answers.

    `application` may be unsaved, for an organization that hasn't saved one yet. A draft may be saved with answers
    missing, so required questions are only enforced with `require_answers`. Fields are named after the question's
    pk; `question_fields` pairs each question with its bound field.
    """

    def __init__(self, *args, application, require_answers=True, **kwargs):
        self.questions = list(application.solicitation.ordered_questions())
        self.saved_answers = (
            {answer.question_id: answer for answer in application.answers.all()} if application.pk else {}
        )
        super().__init__(*args, initial=self._initial(), **kwargs)
        for question in self.questions:
            saved_file_name = self._saved_file_name(question)
            # A file uploaded with an earlier save stays unless a new one replaces it.
            required = require_answers and question.required and not saved_file_name
            field = _answer_field(question, required=required, saved_file_name=saved_file_name)
            _style_widget(field.widget)
            self.fields[answer_field_name(question)] = field

    def question_fields(self):
        return [(question, self[answer_field_name(question)]) for question in self.questions]

    def save(self, *, application, user_email):
        """Writes the answers to `application`, the saved row of the application the form was built for."""
        for question in self.questions:
            self._save_question(
                application=application,
                question=question,
                value=self.cleaned_data[answer_field_name(question)],
                user_email=user_email,
            )

    def _save_question(self, *, application, question, value, user_email):
        if question.question_type == SolicitationQuestion.QuestionType.FILE:
            self._save_file(application=application, question=question, user_email=user_email, file=value)
            return
        if value in (None, ""):
            # Checked against the locked row, not the answers read when the form was built.
            application.answers.filter(question=question).delete()
            return
        self._save_answer(application, question, user_email, answer=_to_json(value))

    def _save_file(self, *, application, question, user_email, file):
        if not file:
            return  # No new upload keeps the saved file.
        previous = application.answers.filter(question=question).first()
        previous_name = previous.file.name if previous and previous.file else None
        self._save_answer(application, question, user_email, file=file)
        if previous_name:
            # Only once committed, so a rolled-back save keeps the file its answer still points to.
            storage = SolicitationApplicationAnswer.file.field.storage
            # Robust, so a storage error doesn't fail the request or stop the confirmation email queued after it.
            transaction.on_commit(lambda: storage.delete(previous_name), robust=True)

    def _save_answer(self, application, question, user_email, **values):
        SolicitationApplicationAnswer.objects.update_or_create(
            application=application,
            question=question,
            defaults={**values, "modified_by": user_email},
            create_defaults={**values, "created_by": user_email, "modified_by": user_email},
        )

    def _initial(self):
        return {
            answer_field_name(question): self.saved_answers[question.pk].answer
            for question in self.questions
            if question.pk in self.saved_answers
        }

    def _saved_file_name(self, question):
        answer = self.saved_answers.get(question.pk)
        return answer.file_name if answer else ""


def answer_field_name(question):
    return f"question_{question.pk}"


def _answer_field(question, *, required, saved_file_name):
    common = {"label": question.text, "help_text": question.help_text, "required": required}
    QuestionType = SolicitationQuestion.QuestionType
    match question.question_type:
        case QuestionType.NUMBER:
            # A text box, not type="number": browsers send a number box they can't parse as empty, and Save draft
            # skips their checks, so "40 people" would clear the saved answer instead of failing validation here.
            return forms.DecimalField(widget=forms.TextInput(attrs={"inputmode": "decimal"}), **common)
        case QuestionType.CHOICE:
            choices = [(option, option) for option in question.choice_options or []]
            return forms.ChoiceField(choices=choices, widget=forms.RadioSelect, **common)
        case QuestionType.DATE:
            return forms.DateField(widget=DATE_INPUT, **common)
        case QuestionType.FILE:
            field = forms.FileField(validators=[validate_answer_file_size], **common)
            field.saved_file_name = saved_file_name
            return field
        case _:
            return forms.CharField(widget=forms.Textarea(attrs={"rows": 4}), **common)


def validate_answer_file_size(file):
    # Applicants include outside, unvetted organizations, so their uploads are capped.
    if file.size > MAX_ANSWER_FILE_SIZE_MB * 1024 * 1024:
        raise forms.ValidationError(
            _("Files can be at most %(size)s MB."), code="file_too_large", params={"size": MAX_ANSWER_FILE_SIZE_MB}
        )


def _style_widget(widget):
    """The app's input styles: text areas get their own, radio buttons keep the template pack's."""
    if isinstance(widget, forms.RadioSelect):
        return
    css_class = "base-textarea" if isinstance(widget, forms.Textarea) else "base-input"
    widget.attrs["class"] = css_class


def _to_json(value):
    """Answers are stored as JSON, so numbers and dates are kept as their text."""
    if isinstance(value, Decimal | date):
        return str(value)
    return value
